"""
fetchers/tushare_fetcher.py
Tushare Pro API 数据源（预留，结构同 AkShareFetcher）

Tushare Pro 为付费 API，需 token 鉴权。
此文件提供骨架实现，各方法待按实际接口文档完善。
"""

import logging
from typing import Optional

import pandas as pd

from .base import BaseFetcher, FetchError

log = logging.getLogger(__name__)


class TushareFetcher(BaseFetcher):
    """
    Tushare Pro API 数据源（预留）。

    Args:
        token: Tushare Pro API token
    """

    def __init__(self, token: str):
        self._token = token
        self._pro = None

    @property
    def source_name(self) -> str:
        return "tushare"

    def connect(self) -> None:
        try:
            import tushare as ts
            self._pro = ts.pro_api(self._token)
            log.info("[tushare] connected")
        except ImportError as e:
            raise FetchError("tushare", "connect", f"tushare not installed: {e}")
        except Exception as e:
            raise FetchError("tushare", "connect", str(e))

    def disconnect(self) -> None:
        self._pro = None

    def _pro_api(self):
        if self._pro is None:
            raise FetchError("tushare", "any", "not connected")
        return self._pro

    # ── 7 个 fetch 方法（骨架，待实现）─────────────────────────────────────────

    def fetch_daily_quote(self, symbols, start, end) -> pd.DataFrame:
        # TODO: self._pro_api().daily(ts_code=",".join(symbols), start_date=..., end_date=...)
        raise FetchError("tushare", "daily_quote", "not implemented yet")

    def fetch_index_quote(self, index_codes, start, end) -> pd.DataFrame:
        raise FetchError("tushare", "index_quote", "not implemented yet")

    def fetch_trade_cal(self, start, end) -> pd.DataFrame:
        raise FetchError("tushare", "trade_cal", "not implemented yet")

    def fetch_stock_info(self) -> pd.DataFrame:
        raise FetchError("tushare", "stock_info", "not implemented yet")

    def fetch_industry(self, symbols, as_of=None) -> pd.DataFrame:
        raise FetchError("tushare", "industry", "not implemented yet")

    def fetch_mktcap(self, symbols, start, end) -> pd.DataFrame:
        raise FetchError("tushare", "mktcap", "not implemented yet")

    def fetch_universe(self, index_codes, start, end) -> pd.DataFrame:
        raise FetchError("tushare", "universe", "not implemented yet")
