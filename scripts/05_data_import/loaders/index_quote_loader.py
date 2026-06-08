"""
loaders/index_quote_loader.py
指数行情写入 dfs://market/index_quote
"""

import pandas as pd

from .base_loader import BaseDDBLoader
from schema_mapping import INDEX_QUOTE_COLS


class IndexQuoteLoader(BaseDDBLoader):
    db_path = "dfs://market"
    table_name = "index_quote"

    def load(self, df: pd.DataFrame, session) -> int:
        self._validate(df, INDEX_QUOTE_COLS[:2])
        return self._append(df, session)
