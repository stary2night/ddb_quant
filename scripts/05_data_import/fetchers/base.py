"""
fetchers/base.py
BaseFetcher ABC + FetchError

所有三类数据源（AkShare / SQL / DolphinDB）的统一抽象接口。
每个子类实现 7 个数据集的 fetch 方法，并声明 source_name。
"""

from abc import ABC, abstractmethod
from typing import Optional
import pandas as pd


class FetchError(Exception):
    """数据获取失败时抛出，由 PipelineRunner 捕获并触发降级逻辑。"""

    def __init__(self, source: str, dataset: str, reason: str):
        self.source = source
        self.dataset = dataset
        self.reason = reason
        super().__init__(f"[{source}] fetch {dataset} failed: {reason}")


class BaseFetcher(ABC):
    """
    数据源抽象基类。

    三类实现：
    - AkShareFetcher  : 纯 Python 库调用，无连接状态
    - SQLFetcher      : SQLAlchemy 引擎，connect() 建连接池
    - DDBFetcher      : dolphindb.session，connect() 建会话
    """

    @property
    @abstractmethod
    def source_name(self) -> str:
        """数据源唯一标识，与 connections.yaml 中 key 对应。
        例如："akshare", "wind_sql", "ddb_prod"
        """
        ...

    # ── 生命周期钩子 ──────────────────────────────────────────────────────────

    def connect(self) -> None:
        """建立连接（如数据库连接池、DDB session）。默认 no-op。"""

    def disconnect(self) -> None:
        """释放连接。默认 no-op。"""

    def supports(self, dataset: str) -> bool:
        """
        声明是否支持某个 dataset。
        返回 False 时 router 自动跳过此 fetcher。
        子类可覆盖以声明不支持的数据集。
        """
        return True

    # ── 7 个数据集抽象方法 ────────────────────────────────────────────────────

    @abstractmethod
    def fetch_daily_quote(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        获取日频股票行情。

        Args:
            symbols: 股票代码列表，格式视 source 而定
                     (AkShare: "000001", SQL/DDB: "000001.SZ")
            start: 起始日期 "YYYY-MM-DD"
            end:   结束日期 "YYYY-MM-DD"

        Returns:
            包含原始列的 DataFrame，transformer 负责后续清洗
        Raises:
            FetchError: 获取失败时
        """
        ...

    @abstractmethod
    def fetch_index_quote(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        获取指数行情。

        Args:
            index_codes: 指数代码列表，例如 ["000300", "000905"]
        """
        ...

    @abstractmethod
    def fetch_trade_cal(
        self,
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        获取交易日历。

        Returns:
            至少包含日期列的 DataFrame，transformer 统一加 is_trade_day=True
        """
        ...

    @abstractmethod
    def fetch_stock_info(self) -> pd.DataFrame:
        """
        获取股票基本信息（全量快照，无时间参数）。

        Returns:
            包含股票代码、名称、上市/退市日期、行业等信息的 DataFrame
        """
        ...

    @abstractmethod
    def fetch_industry(
        self,
        symbols: list[str],
        as_of: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        获取行业分类数据。

        Args:
            symbols: 股票代码列表
            as_of:   截止日期（部分 source 支持历史分类查询）
        """
        ...

    @abstractmethod
    def fetch_mktcap(
        self,
        symbols: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """获取日频市值数据（总市值、流通市值、总股本）。"""
        ...

    @abstractmethod
    def fetch_universe(
        self,
        index_codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """
        获取指数成分（证券池）历史数据。

        Args:
            index_codes: 指数代码列表，例如 ["000300", "000905"]

        Returns:
            包含成分变动历史的 DataFrame
        """
        ...

    # ── 工具方法 ─────────────────────────────────────────────────────────────

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(source={self.source_name!r})"
