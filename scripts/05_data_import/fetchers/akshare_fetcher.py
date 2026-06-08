"""
fetchers/akshare_fetcher.py
AkShare API 数据源实现

特点：
- 纯 Python 库调用，无需 connect/disconnect
- 每次 API 调用后 sleep(rate_limit_sleep) 避免频率限制
- 股票代码格式：6位数字（不含后缀），AkShare 原生格式
"""

import logging
import time
from typing import Optional

import pandas as pd

from .base import BaseFetcher, FetchError

log = logging.getLogger(__name__)

# AkShare 默认限速（秒）
DEFAULT_RATE_LIMIT = 0.35


class AkShareFetcher(BaseFetcher):
    """
    AkShare 免费 API 数据源。

    所有方法返回原始 DataFrame（含中文列名），
    由 transformers/ 负责重命名和清洗。
    """

    def __init__(self, rate_limit_sleep: float = DEFAULT_RATE_LIMIT):
        self._rate_limit = rate_limit_sleep
        # 延迟导入，避免未安装时报错
        self._ak = None

    @property
    def source_name(self) -> str:
        return "akshare"

    def _import_ak(self):
        if self._ak is None:
            try:
                import akshare as ak
                self._ak = ak
            except ImportError as e:
                raise FetchError("akshare", "any", f"akshare not installed: {e}")
        return self._ak

    def _sleep(self):
        time.sleep(self._rate_limit)

    # ── 7 个 fetch 方法 ───────────────────────────────────────────────────────

    def fetch_daily_quote(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        逐股获取前复权日频行情，合并返回。

        AkShare 接口：stock_zh_a_hist(symbol, period, start_date, end_date, adjust)
        返回列：日期, 股票代码, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率
        """
        ak = self._import_ak()
        # 日期格式：YYYY-MM-DD → YYYYMMDD（AkShare 要求）
        start_fmt = start.replace("-", "")
        end_fmt = end.replace("-", "")
        parts = []
        for sym in symbols:
            # AkShare 用 6 位纯数字代码（去掉后缀）
            raw_code = sym.split(".")[0] if "." in sym else sym
            try:
                df = ak.stock_zh_a_hist(
                    symbol=raw_code,
                    period="daily",
                    start_date=start_fmt,
                    end_date=end_fmt,
                    adjust="qfq",   # 前复权
                )
                if df is not None and not df.empty:
                    df["_raw_symbol"] = raw_code  # 保留原始代码供 transformer 使用
                    parts.append(df)
            except Exception as e:
                log.warning(f"[akshare] daily_quote {raw_code} failed: {e}")
            self._sleep()

        if not parts:
            raise FetchError("akshare", "daily_quote", f"all symbols failed for {start}~{end}")
        return pd.concat(parts, ignore_index=True)

    def fetch_index_quote(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        获取指数行情。

        AkShare 接口：index_zh_a_hist(symbol, period, start_date, end_date)
        """
        ak = self._import_ak()
        start_fmt = start.replace("-", "")
        end_fmt = end.replace("-", "")
        parts = []
        for code in index_codes:
            try:
                df = ak.index_zh_a_hist(
                    symbol=code,
                    period="daily",
                    start_date=start_fmt,
                    end_date=end_fmt,
                )
                if df is not None and not df.empty:
                    df["_index_code"] = code
                    parts.append(df)
            except Exception as e:
                log.warning(f"[akshare] index_quote {code} failed: {e}")
            self._sleep()

        if not parts:
            raise FetchError("akshare", "index_quote", f"all indices failed for {start}~{end}")
        return pd.concat(parts, ignore_index=True)

    def fetch_trade_cal(self, start: str, end: str) -> pd.DataFrame:
        """
        获取交易日历。

        AkShare 接口：tool_trade_date_hist_sina()
        返回所有历史交易日，transformer 负责按 start/end 过滤。
        """
        ak = self._import_ak()
        try:
            df = ak.tool_trade_date_hist_sina()
            self._sleep()
        except Exception as e:
            raise FetchError("akshare", "trade_cal", str(e))
        if df is None or df.empty:
            raise FetchError("akshare", "trade_cal", "empty response")
        # 附加 start/end 参数供 transformer 过滤
        df.attrs["fetch_start"] = start
        df.attrs["fetch_end"] = end
        return df

    def fetch_stock_info(self) -> pd.DataFrame:
        """
        获取 A 股股票列表（全量快照）。

        优先使用 stock_info_a_code_name()；若 SSL 错误则降级到
        stock_zh_a_spot_em()（东方财富行情接口，字段更丰富）。
        """
        ak = self._import_ak()
        # 优先尝试基础列表接口
        try:
            df = ak.stock_info_a_code_name()
            self._sleep()
            if df is not None and not df.empty:
                df.attrs["_stock_info_source"] = "code_name"
                return df
        except Exception as e:
            log.warning(f"[akshare] stock_info_a_code_name failed: {e}, falling back to spot_em")

        # 降级：东方财富实时行情（包含代码、名称、总市值等）
        try:
            df = ak.stock_zh_a_spot_em()
            self._sleep()
        except Exception as e:
            raise FetchError("akshare", "stock_info", str(e))
        if df is None or df.empty:
            raise FetchError("akshare", "stock_info", "empty response from spot_em")
        df.attrs["_stock_info_source"] = "spot_em"
        return df

    def fetch_industry(
        self,
        symbols: list[str],
        as_of: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        获取申万一级行业分类（当前时点快照）。

        AkShare 接口：stock_board_industry_name_em() + stock_board_industry_cons_em()
        注：AkShare 无完整历史行业分类接口，返回当前快照。
        """
        ak = self._import_ak()
        try:
            # 获取所有申万一级行业板块
            boards = ak.stock_board_industry_name_em()
            self._sleep()
        except Exception as e:
            raise FetchError("akshare", "industry", f"fetch board list failed: {e}")

        parts = []
        for _, row in boards.iterrows():
            board_name = row.get("板块名称", row.iloc[0])
            try:
                cons = ak.stock_board_industry_cons_em(symbol=board_name)
                if cons is not None and not cons.empty:
                    cons["_sw1"] = board_name
                    parts.append(cons)
                self._sleep()
            except Exception as e:
                log.warning(f"[akshare] industry board {board_name!r} failed: {e}")

        if not parts:
            raise FetchError("akshare", "industry", "all boards failed")

        df = pd.concat(parts, ignore_index=True)
        df.attrs["fetch_as_of"] = as_of or pd.Timestamp.today().strftime("%Y-%m-%d")
        return df

    def fetch_mktcap(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        获取市值数据。

        AkShare spot 接口只有当日快照（stock_zh_a_spot_em），
        历史市值通过 daily_quote 的 close × 股本 近似，
        此处返回当日快照 + 总股本字段，transformer 负责计算历史市值。

        对于有历史数据需求，应优先使用 wind_sql 或 ddb_prod。
        """
        ak = self._import_ak()
        try:
            df = ak.stock_zh_a_spot_em()
            self._sleep()
        except Exception as e:
            raise FetchError("akshare", "mktcap", str(e))
        if df is None or df.empty:
            raise FetchError("akshare", "mktcap", "empty response")
        df.attrs["fetch_start"] = start
        df.attrs["fetch_end"] = end
        return df

    def fetch_universe(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        获取指数成分历史（各期成分变动）。

        AkShare 接口：index_stock_cons_weight_csindex(symbol)
        返回最新成分及权重，transformer 按季度构建历史记录。
        """
        ak = self._import_ak()
        parts = []
        for code in index_codes:
            try:
                df = ak.index_stock_cons_weight_csindex(symbol=code)
                if df is not None and not df.empty:
                    df["_index_code"] = code
                    parts.append(df)
                self._sleep()
            except Exception as e:
                log.warning(f"[akshare] universe {code} failed: {e}")

        if not parts:
            raise FetchError("akshare", "universe", "all index codes failed")

        result = pd.concat(parts, ignore_index=True)
        result.attrs["fetch_start"] = start
        result.attrs["fetch_end"] = end
        return result

    def supports(self, dataset: str) -> bool:
        # AkShare 的历史市值数据质量较低，标记为支持但优先级低
        return True
