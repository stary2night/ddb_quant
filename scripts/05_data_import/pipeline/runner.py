"""
pipeline/runner.py
ETL 编排：路由 → fetch → 缓存 → transform → load → state

完整执行流程（per dataset, per source）：
1. 从 StateTracker 计算增量 fetch 范围
2. 按优先级遍历 fetcher 列表
   2a. 检查 ParquetCache 是否命中（上次 fetch 成功但 load 失败）
   2b. fetcher.connect() → fetch_*() → fetcher.disconnect()
       └─ FetchError → mark_error() → continue（降级下一个 source）
   2c. ParquetCache.save_daily()  ← 原始数据落地
   2d. transform_fn(raw_df)       ← 清洗 + 对齐 schema
   2e. _validate()                ← 列完整性 + 非空检查
   2f. load_fn(cleaned_df, ddb)   ← 分批 append!（每批 50k 行）
   2g. tracker.mark_success()
   └─ return True（成功，停止遍历其他 source）
3. 所有 source 均失败 → log.error → return False
"""

import logging
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional

import dolphindb as ddb
import pandas as pd

from pipeline.router import SourceRouter
from cache.parquet_cache import ParquetCache
from fetchers.base import FetchError
from loaders.daily_quote_loader import DailyQuoteLoader
from loaders.index_quote_loader import IndexQuoteLoader
from loaders.base_data_loader import MktcapLoader, IndustryLoader, TradeCalLoader
from loaders.stock_info_loader import StockInfoLoader
from loaders.universe_loader import UniverseLoader
from state.tracker import StateTracker
from transformers import daily_quote as t_daily_quote
from transformers import index_quote as t_index_quote
from transformers import trade_cal as t_trade_cal
from transformers import stock_info as t_stock_info
from transformers import mktcap as t_mktcap
from transformers import industry as t_industry
from transformers import universe as t_universe

log = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).parents[3]   # pipeline → 05_data_import → scripts → ddb_quant
_DEFAULT_DB_PATH = _PROJECT_ROOT / "data" / "etl_state.sqlite"
_DEFAULT_CACHE_ROOT = _PROJECT_ROOT / "data" / "raw_cache"
_DEFAULT_START = "2015-01-01"

# ── Dataset 注册表：dataset 名 → (transform_fn, loader_instance, fetch_method_name) ──
# fetch_method_name 对应 BaseFetcher 上的方法名

_LOADERS = {
    "daily_quote":  DailyQuoteLoader(),
    "index_quote":  IndexQuoteLoader(),
    "trade_cal":    TradeCalLoader(),
    "stock_info":   StockInfoLoader(),
    "mktcap":       MktcapLoader(),
    "industry":     IndustryLoader(),
    "universe":     UniverseLoader(),
}

_TRANSFORM_FNS: dict[str, Callable] = {
    "daily_quote":  t_daily_quote.transform,
    "index_quote":  t_index_quote.transform,
    "trade_cal":    t_trade_cal.transform,
    "stock_info":   t_stock_info.transform,
    "mktcap":       t_mktcap.transform,
    "industry":     t_industry.transform,
    "universe":     t_universe.transform,
}

_FETCH_METHODS: dict[str, str] = {
    "daily_quote": "fetch_daily_quote",
    "index_quote": "fetch_index_quote",
    "trade_cal":   "fetch_trade_cal",
    "stock_info":  "fetch_stock_info",
    "mktcap":      "fetch_mktcap",
    "industry":    "fetch_industry",
    "universe":    "fetch_universe",
}


class PipelineRunner:
    """
    ETL 编排器。

    Usage:
        runner = PipelineRunner(ddb_session=s)
        ok = runner.run_dataset("trade_cal", start="2024-01-01", end="2024-12-31")
        runner.run_all()
    """

    def __init__(
        self,
        ddb_session=None,
        ddb_host: str = "localhost",
        ddb_port: int = 8848,
        ddb_user: str = "admin",
        ddb_pwd: str = "123456",
        state_db: str | Path = _DEFAULT_DB_PATH,
        cache_root: str | Path = _DEFAULT_CACHE_ROOT,
        sources_yaml: str | Path | None = None,
        connections_yaml: str | Path | None = None,
        default_start: str = _DEFAULT_START,
    ):
        # DDB 连接（外部传入优先；否则自动建连）
        self._external_session = ddb_session is not None
        if ddb_session is not None:
            self._session = ddb_session
        else:
            self._ddb_host = ddb_host
            self._ddb_port = ddb_port
            self._ddb_user = ddb_user
            self._ddb_pwd = ddb_pwd
            self._session = None

        self._tracker = StateTracker(state_db)
        self._cache = ParquetCache(cache_root)
        self._default_start = default_start

        # 路由器
        router_kwargs: dict[str, Any] = {}
        if sources_yaml:
            router_kwargs["sources_yaml"] = sources_yaml
        if connections_yaml:
            router_kwargs["connections_yaml"] = connections_yaml
        self._router = SourceRouter(**router_kwargs)

    # ── 公开 API ──────────────────────────────────────────────────────────────

    def run_dataset(
        self,
        dataset: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
        force: bool = False,
    ) -> bool:
        """
        运行单个 dataset 的 ETL。

        Args:
            dataset: dataset 名称（见 sources.yaml）
            start:   手动指定起始日期（覆盖 state 中的增量逻辑）
            end:     截止日期（默认今日）
            force:   True 时重置 state，从 default_start 开始

        Returns:
            True 表示至少有一个 source 成功；False 表示全部失败
        """
        end = end or date.today().isoformat()
        fetchers = self._router.get_fetchers_for(dataset)
        if not fetchers:
            log.error(f"[runner] no fetchers configured for '{dataset}'")
            return False

        params = self._router.get_params(dataset)

        for fetcher in fetchers:
            src = fetcher.source_name

            # 计算增量范围
            if force:
                self._tracker.reset(dataset, src)
            fetch_start = start or self._tracker.get_fetch_start(dataset, src, self._default_start)

            if fetch_start > end:
                log.info(f"[runner] {dataset}/{src}: already up-to-date (last={fetch_start}, end={end})")
                return True

            log.info(f"[runner] {dataset}/{src}: fetch {fetch_start} ~ {end}")

            # 尝试从 Parquet 缓存恢复（上次 fetch 成功但 load 失败的情形）
            raw_df = self._try_load_cache(dataset, src, fetch_start, end)
            if raw_df is None:
                # 需要重新 fetch
                try:
                    fetcher.connect()
                    raw_df = self._do_fetch(fetcher, dataset, fetch_start, end, params)
                    fetcher.disconnect()
                except FetchError as e:
                    log.warning(f"[runner] {dataset}/{src}: FetchError → {e}, trying next source")
                    self._tracker.mark_error(dataset, src, str(e))
                    try:
                        fetcher.disconnect()
                    except Exception:
                        pass
                    continue
                except Exception as e:
                    log.warning(f"[runner] {dataset}/{src}: unexpected error → {e}, trying next source")
                    self._tracker.mark_error(dataset, src, str(e))
                    try:
                        fetcher.disconnect()
                    except Exception:
                        pass
                    continue

                # 原始数据落地 Parquet
                try:
                    self._cache.save(dataset, src, raw_df)
                except Exception as e:
                    log.warning(f"[runner] cache save failed: {e} (continuing)")

            # Transform
            try:
                cleaned_df = self._do_transform(dataset, src, raw_df, fetch_start, end, params)
            except Exception as e:
                log.error(f"[runner] {dataset}/{src}: transform failed → {e}")
                self._tracker.mark_error(dataset, src, str(e))
                continue

            # Validate
            try:
                self._validate(dataset, cleaned_df)
            except ValueError as e:
                log.error(f"[runner] {dataset}/{src}: validation failed → {e}")
                self._tracker.mark_error(dataset, src, str(e))
                continue

            # Load to DDB
            try:
                session = self._get_session()
                loader = _LOADERS[dataset]
                written = loader.load(cleaned_df, session)
                log.info(f"[runner] {dataset}/{src}: loaded {written} rows to DDB")
            except Exception as e:
                log.error(f"[runner] {dataset}/{src}: load failed → {e}")
                self._tracker.mark_error(dataset, src, str(e))
                continue

            # 成功
            self._tracker.mark_success(dataset, src, end)
            return True

        log.error(f"[runner] {dataset}: ALL sources failed")
        return False

    def run_all(
        self,
        start: Optional[str] = None,
        end: Optional[str] = None,
        force: bool = False,
    ) -> dict[str, bool]:
        """
        运行所有 dataset 的 ETL。

        Returns:
            {dataset: success} 字典
        """
        results = {}
        for dataset in self._router.get_all_datasets():
            results[dataset] = self.run_dataset(dataset, start=start, end=end, force=force)
        return results

    # ── 内部方法 ──────────────────────────────────────────────────────────────

    def _get_session(self):
        if self._session is not None:
            return self._session
        # 懒建连接
        s = ddb.session()
        s.connect(self._ddb_host, self._ddb_port, self._ddb_user, self._ddb_pwd)
        self._session = s
        return s

    def close(self) -> None:
        """释放 DDB 连接（非外部传入时）。"""
        if not self._external_session and self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _do_fetch(
        self,
        fetcher,
        dataset: str,
        start: str,
        end: str,
        params: dict,
    ) -> pd.DataFrame:
        """调用 fetcher 上对应的 fetch_* 方法。"""
        method_name = _FETCH_METHODS.get(dataset)
        if method_name is None:
            raise FetchError(fetcher.source_name, dataset, f"unknown dataset: {dataset}")

        method = getattr(fetcher, method_name)

        # 根据 dataset 决定参数签名
        if dataset in ("daily_quote", "mktcap"):
            symbols = params.get("symbols", [])
            if not symbols:
                log.warning(f"[runner] {dataset}: no symbols configured in params, using empty list")
            return method(symbols=symbols, start=start, end=end)

        elif dataset in ("index_quote", "universe"):
            index_codes = params.get("index_codes", ["000300", "000905", "000852", "000016"])
            return method(index_codes=index_codes, start=start, end=end)

        elif dataset == "trade_cal":
            return method(start=start, end=end)

        elif dataset == "stock_info":
            return method()

        elif dataset == "industry":
            symbols = params.get("symbols", [])
            return method(symbols=symbols, as_of=end)

        else:
            return method(start=start, end=end)

    def _do_transform(
        self,
        dataset: str,
        source: str,
        raw_df: pd.DataFrame,
        start: str,
        end: str,
        params: dict,
    ) -> pd.DataFrame:
        """调用对应的 transformer 函数。"""
        transform_fn = _TRANSFORM_FNS.get(dataset)
        if transform_fn is None:
            raise ValueError(f"No transformer for dataset: {dataset}")

        # 传递 source 和必要的额外参数
        kwargs: dict[str, Any] = {"source": source}
        if dataset == "daily_quote":
            # AkShare 返回"手"，SQL/DDB 返回"股"
            kwargs["volume_unit"] = "lots" if source == "akshare" else "shares"
        elif dataset in ("mktcap", "industry", "universe"):
            kwargs["as_of_date"] = end
        elif dataset == "trade_cal":
            kwargs["start"] = start
            kwargs["end"] = end

        return transform_fn(raw_df, **kwargs)

    def _validate(self, dataset: str, df: pd.DataFrame) -> None:
        """基础验证：非空 + 行数 > 0。"""
        if df.empty:
            raise ValueError(f"{dataset}: transformed DataFrame is empty")

        # 前两列（通常是 date + symbol/key）不允许全空
        required = df.columns[:2].tolist()
        for col in required:
            if df[col].isna().all():
                raise ValueError(f"{dataset}: column '{col}' is entirely null")

    def _try_load_cache(
        self,
        dataset: str,
        source: str,
        start: str,
        end: str,
    ) -> Optional[pd.DataFrame]:
        """
        尝试从 Parquet 缓存加载（上次 fetch 成功但 load 失败的情形）。
        仅当缓存完整覆盖所需日期范围时才使用。
        """
        cached = self._cache.load_range(dataset, source, start, end)
        if cached is not None and not cached.empty:
            log.info(f"[runner] {dataset}/{source}: using cached data ({len(cached)} rows)")
            return cached
        return None
