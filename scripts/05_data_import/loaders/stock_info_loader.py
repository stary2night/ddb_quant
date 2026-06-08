"""
loaders/stock_info_loader.py
股票基本信息写入 dfs://base_info/stock_info
"""

import pandas as pd

from .base_loader import BaseDDBLoader
from schema_mapping import STOCK_INFO_COLS


class StockInfoLoader(BaseDDBLoader):
    db_path = "dfs://base_info"
    table_name = "stock_info"

    def load(self, df: pd.DataFrame, session) -> int:
        self._validate(df, STOCK_INFO_COLS[:1])  # symbol 必须存在
        return self._append(df, session)
