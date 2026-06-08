"""
loaders/daily_quote_loader.py
日频行情写入 dfs://market/daily_quote
"""

import pandas as pd

from .base_loader import BaseDDBLoader
from schema_mapping import DAILY_QUOTE_COLS


class DailyQuoteLoader(BaseDDBLoader):
    db_path = "dfs://market"
    table_name = "daily_quote"

    def load(self, df: pd.DataFrame, session) -> int:
        self._validate(df, DAILY_QUOTE_COLS[:4])  # date, symbol, open, high 必须存在
        return self._append(df, session)
