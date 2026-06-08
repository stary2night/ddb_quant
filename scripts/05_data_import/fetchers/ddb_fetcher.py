"""
fetchers/ddb_fetcher.py
DolphinDB-to-DolphinDB 数据迁移 fetcher

从另一个 DolphinDB 实例查询数据，返回 DataFrame。
适用场景：数据源是已有生产 DDB 实例，目标是本地研究 DDB 实例。
"""

import logging
from typing import Optional

import pandas as pd

from .base import BaseFetcher, FetchError

log = logging.getLogger(__name__)


class DDBFetcher(BaseFetcher):
    """
    DolphinDB 数据源（跨实例数据迁移）。

    通过 dolphindb.session 连接源端实例，查询结果以 DataFrame 返回。
    SDK 原生支持 DataFrame 输出，无需额外转换。

    Args:
        source_name_: 数据源唯一标识（对应 connections.yaml key，如 "ddb_prod"）
        host, port, user, pwd: DDB 连接参数
        db_map: dataset → {db, table} 的映射
    """

    def __init__(
        self,
        source_name_: str,
        host: str,
        port: int,
        user: str,
        pwd: str,
        db_map: dict[str, dict[str, str]],
    ):
        self._source_name = source_name_
        self._host = host
        self._port = port
        self._user = user
        self._pwd = pwd
        self._db_map = db_map
        self._session = None

    @property
    def source_name(self) -> str:
        return self._source_name

    # ── 生命周期 ──────────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            import dolphindb as ddb

            s = ddb.session()
            s.connect(self._host, self._port, self._user, self._pwd)
            self._session = s
            log.info(f"[ddb] {self.source_name}: connected to {self._host}:{self._port}")
        except Exception as e:
            raise FetchError(self.source_name, "connect", str(e))

    def disconnect(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None
            log.info(f"[ddb] {self.source_name}: disconnected")

    def supports(self, dataset: str) -> bool:
        return dataset in self._db_map

    # ── 内部工具 ──────────────────────────────────────────────────────────────

    def _db_table(self, dataset: str) -> tuple[str, str]:
        if dataset not in self._db_map:
            raise FetchError(
                self.source_name, dataset,
                f"dataset not in db_map: {list(self._db_map.keys())}"
            )
        entry = self._db_map[dataset]
        return entry["db"], entry["table"]

    def _run(self, script: str) -> pd.DataFrame:
        if self._session is None:
            raise FetchError(self.source_name, "query", "not connected, call connect() first")
        try:
            result = self._session.run(script)
            if result is None:
                return pd.DataFrame()
            return result
        except Exception as e:
            raise FetchError(self.source_name, "query", str(e))

    def _load_table_query(
        self,
        dataset: str,
        where_clause: str,
        params: dict | None = None,
    ) -> pd.DataFrame:
        db, tbl = self._db_table(dataset)
        # DDB SQL：select * from loadTable(db, tbl) where ...
        script = f"""
            t = loadTable('{db}', '{tbl}')
            select * from t where {where_clause}
        """
        return self._run(script)

    # ── 7 个 fetch 方法 ───────────────────────────────────────────────────────

    def fetch_daily_quote(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        # DDB symbol 向量字面量：`000001.SZ`000002.SZ...
        sym_vec = self._ddb_symbol_vec(symbols)
        where = f"date >= {self._ddb_date(start)} AND date <= {self._ddb_date(end)} AND symbol in {sym_vec}"
        df = self._load_table_query("daily_quote", where)
        if df.empty:
            raise FetchError(self.source_name, "daily_quote", "no data")
        return df

    def fetch_index_quote(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        # 指数 symbol 格式：000300.IDX
        idx_syms = [f"{c}.IDX" for c in index_codes]
        sym_vec = self._ddb_symbol_vec(idx_syms)
        where = f"date >= {self._ddb_date(start)} AND date <= {self._ddb_date(end)} AND symbol in {sym_vec}"
        df = self._load_table_query("index_quote", where)
        if df.empty:
            raise FetchError(self.source_name, "index_quote", "no data")
        return df

    def fetch_trade_cal(self, start: str, end: str) -> pd.DataFrame:
        where = f"date >= {self._ddb_date(start)} AND date <= {self._ddb_date(end)} AND is_trade_day = true"
        df = self._load_table_query("trade_cal", where)
        if df.empty:
            raise FetchError(self.source_name, "trade_cal", "no data")
        return df

    def fetch_stock_info(self) -> pd.DataFrame:
        db, tbl = self._db_table("stock_info")
        df = self._run(f"select * from loadTable('{db}', '{tbl}')")
        if df.empty:
            raise FetchError(self.source_name, "stock_info", "no data")
        return df

    def fetch_industry(
        self,
        symbols: list[str],
        as_of: Optional[str] = None,
    ) -> pd.DataFrame:
        sym_vec = self._ddb_symbol_vec(symbols)
        if as_of:
            where = f"date = {self._ddb_date(as_of)} AND symbol in {sym_vec}"
        else:
            # 取最新一期
            db, tbl = self._db_table("industry")
            where = f"date = exec max(date) from loadTable('{db}', '{tbl}') AND symbol in {sym_vec}"
        df = self._load_table_query("industry", where)
        if df.empty:
            raise FetchError(self.source_name, "industry", "no data")
        return df

    def fetch_mktcap(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        sym_vec = self._ddb_symbol_vec(symbols)
        where = f"date >= {self._ddb_date(start)} AND date <= {self._ddb_date(end)} AND symbol in {sym_vec}"
        df = self._load_table_query("mktcap", where)
        if df.empty:
            raise FetchError(self.source_name, "mktcap", "no data")
        return df

    def fetch_universe(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        univ_names = self._ddb_symbol_vec(index_codes)
        where = f"date >= {self._ddb_date(start)} AND date <= {self._ddb_date(end)} AND univ_name in {univ_names}"
        df = self._load_table_query("universe", where)
        if df.empty:
            raise FetchError(self.source_name, "universe", "no data")
        return df

    # ── DDB 字面量工具 ────────────────────────────────────────────────────────

    @staticmethod
    def _ddb_date(date_str: str) -> str:
        """将 "YYYY-MM-DD" 转为 DDB 日期字面量 YYYY.MM.DD。"""
        return date_str.replace("-", ".")

    @staticmethod
    def _ddb_symbol_vec(symbols: list[str]) -> str:
        """
        将 Python 列表转为 DDB symbol 向量字面量。
        例如：["000001.SZ", "600000.SH"] → `000001.SZ`600000.SH
        """
        return "`" + "`".join(symbols)
