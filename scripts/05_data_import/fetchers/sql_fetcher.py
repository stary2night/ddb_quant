"""
fetchers/sql_fetcher.py
SQLAlchemy 通用 SQL 数据源实现

支持任意 SQLAlchemy 兼容的数据库：
- Wind 金融数据库（MySQL/SQL Server）
- Choice 金融终端数据库
- 自建 MySQL / PostgreSQL
"""

import logging
from typing import Optional

import pandas as pd

from .base import BaseFetcher, FetchError

log = logging.getLogger(__name__)


class SQLFetcher(BaseFetcher):
    """
    SQLAlchemy 通用 SQL 数据源。

    通过 connections.yaml 中的 dsn 和 table_map 配置注入，
    不硬编码任何数据库特定的表名或字段名。

    Args:
        source_name_: 数据源唯一标识（对应 connections.yaml 中的 key）
        dsn:          SQLAlchemy DSN 字符串
        table_map:    dataset 名称 → 源端表名的映射
        pool_size:    连接池大小（默认 5）
        pool_timeout: 连接超时秒数（默认 30）
    """

    def __init__(
        self,
        source_name_: str,
        dsn: str,
        table_map: dict[str, str],
        pool_size: int = 5,
        pool_timeout: int = 30,
    ):
        self._source_name = source_name_
        self._dsn = dsn
        self._table_map = table_map
        self._pool_size = pool_size
        self._pool_timeout = pool_timeout
        self._engine = None

    @property
    def source_name(self) -> str:
        return self._source_name

    # ── 生命周期 ──────────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            from sqlalchemy import create_engine

            self._engine = create_engine(
                self._dsn,
                pool_size=self._pool_size,
                connect_args={"connect_timeout": self._pool_timeout},
            )
            # 测试连接
            with self._engine.connect() as conn:
                conn.execute(  # type: ignore[attr-defined]
                    __import__("sqlalchemy").text("SELECT 1")
                )
            log.info(f"[sql] {self.source_name}: connected")
        except Exception as e:
            raise FetchError(self.source_name, "connect", str(e))

    def disconnect(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
            log.info(f"[sql] {self.source_name}: disconnected")

    def supports(self, dataset: str) -> bool:
        return dataset in self._table_map

    # ── 内部工具 ──────────────────────────────────────────────────────────────

    def _table(self, dataset: str) -> str:
        if dataset not in self._table_map:
            raise FetchError(
                self.source_name, dataset,
                f"dataset not in table_map: {list(self._table_map.keys())}"
            )
        return self._table_map[dataset]

    def _read(self, sql: str, params: dict | None = None) -> pd.DataFrame:
        if self._engine is None:
            raise FetchError(self.source_name, "query", "not connected, call connect() first")
        try:
            from sqlalchemy import text
            with self._engine.connect() as conn:
                return pd.read_sql(text(sql), conn, params=params)
        except Exception as e:
            raise FetchError(self.source_name, "query", str(e))

    # ── 7 个 fetch 方法 ───────────────────────────────────────────────────────

    def fetch_daily_quote(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        从 SQL 数据库读取日频行情。

        注：SQL 数据库通常存储原始（未复权）数据，或单独存储复权因子。
        返回原始数据，transformer 负责应用 adjfactor。
        """
        tbl = self._table("daily_quote")
        # 通用查询：假设表有 trade_date / S_INFO_WINDCODE / 价格字段
        # 实际字段名通过 transformer 的 RENAME 映射处理
        in_clause = ", ".join(f":sym{i}" for i in range(len(symbols)))
        params = {"start": start, "end": end}
        params.update({f"sym{i}": s for i, s in enumerate(symbols)})
        sql = f"""
            SELECT *
            FROM {tbl}
            WHERE TRADE_DT >= :start
              AND TRADE_DT <= :end
              AND S_INFO_WINDCODE IN ({in_clause})
        """
        try:
            df = self._read(sql, params)
        except FetchError:
            raise
        except Exception as e:
            raise FetchError(self.source_name, "daily_quote", str(e))
        if df.empty:
            log.warning(f"[sql] {self.source_name} daily_quote: no data {start}~{end}")
        return df

    def fetch_index_quote(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        tbl = self._table("index_quote")
        in_clause = ", ".join(f":idx{i}" for i in range(len(index_codes)))
        params = {"start": start, "end": end}
        params.update({f"idx{i}": c for i, c in enumerate(index_codes)})
        sql = f"""
            SELECT *
            FROM {tbl}
            WHERE TRADE_DT >= :start
              AND TRADE_DT <= :end
              AND S_INFO_WINDCODE IN ({in_clause})
        """
        df = self._read(sql, params)
        if df.empty:
            raise FetchError(self.source_name, "index_quote", "no data")
        return df

    def fetch_trade_cal(self, start: str, end: str) -> pd.DataFrame:
        tbl = self._table("trade_cal")
        sql = f"""
            SELECT TRADE_DT as trade_date
            FROM {tbl}
            WHERE TRADE_DT >= :start
              AND TRADE_DT <= :end
              AND S_MKT_CODE = '83'
            ORDER BY TRADE_DT
        """
        df = self._read(sql, {"start": start, "end": end})
        if df.empty:
            raise FetchError(self.source_name, "trade_cal", "no data")
        return df

    def fetch_stock_info(self) -> pd.DataFrame:
        tbl = self._table("stock_info")
        sql = f"SELECT * FROM {tbl}"
        df = self._read(sql)
        if df.empty:
            raise FetchError(self.source_name, "stock_info", "no data")
        return df

    def fetch_industry(
        self,
        symbols: list[str],
        as_of: Optional[str] = None,
    ) -> pd.DataFrame:
        tbl = self._table("industry")
        in_clause = ", ".join(f":sym{i}" for i in range(len(symbols)))
        params = {f"sym{i}": s for i, s in enumerate(symbols)}
        if as_of:
            params["as_of"] = as_of
            date_filter = "AND ENTRY_DT <= :as_of AND (REMOVE_DT > :as_of OR REMOVE_DT IS NULL)"
        else:
            date_filter = ""
        sql = f"""
            SELECT *
            FROM {tbl}
            WHERE S_INFO_WINDCODE IN ({in_clause})
            {date_filter}
        """
        df = self._read(sql, params)
        if df.empty:
            raise FetchError(self.source_name, "industry", "no data")
        return df

    def fetch_mktcap(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        tbl = self._table("mktcap")
        in_clause = ", ".join(f":sym{i}" for i in range(len(symbols)))
        params = {"start": start, "end": end}
        params.update({f"sym{i}": s for i, s in enumerate(symbols)})
        sql = f"""
            SELECT *
            FROM {tbl}
            WHERE TRADE_DT >= :start
              AND TRADE_DT <= :end
              AND S_INFO_WINDCODE IN ({in_clause})
        """
        df = self._read(sql, params)
        if df.empty:
            raise FetchError(self.source_name, "mktcap", "no data")
        return df

    def fetch_universe(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        tbl = self._table("universe")
        in_clause = ", ".join(f":idx{i}" for i in range(len(index_codes)))
        params = {"start": start, "end": end}
        params.update({f"idx{i}": c for i, c in enumerate(index_codes)})
        sql = f"""
            SELECT *
            FROM {tbl}
            WHERE ENTRY_DT >= :start
              AND (REMOVE_DT <= :end OR REMOVE_DT IS NULL)
              AND S_INFO_WINDCODE IN ({in_clause})
        """
        df = self._read(sql, params)
        if df.empty:
            raise FetchError(self.source_name, "universe", "no data")
        return df
