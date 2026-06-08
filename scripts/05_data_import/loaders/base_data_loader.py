"""
loaders/base_data_loader.py
基础数据写入 dfs://base（mktcap / industry / trade_cal）
"""

import pandas as pd

from .base_loader import BaseDDBLoader
from schema_mapping import MKTCAP_COLS, INDUSTRY_COLS, TRADE_CAL_COLS


class MktcapLoader(BaseDDBLoader):
    db_path = "dfs://base"
    table_name = "mktcap"

    def load(self, df: pd.DataFrame, session) -> int:
        self._validate(df, MKTCAP_COLS[:2])
        return self._append(df, session)


class IndustryLoader(BaseDDBLoader):
    db_path = "dfs://base"
    table_name = "industry"

    def load(self, df: pd.DataFrame, session) -> int:
        self._validate(df, INDUSTRY_COLS[:2])
        return self._append(df, session)


class TradeCalLoader(BaseDDBLoader):
    db_path = "dfs://base"
    table_name = "trade_cal"

    def load(self, df: pd.DataFrame, session) -> int:
        self._validate(df, TRADE_CAL_COLS[:1])
        return self._append(df, session)
