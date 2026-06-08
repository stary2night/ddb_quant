"""
loaders/universe_loader.py
证券池写入 dfs://universe/universe_data
"""

import pandas as pd

from .base_loader import BaseDDBLoader
from schema_mapping import UNIVERSE_COLS


class UniverseLoader(BaseDDBLoader):
    db_path = "dfs://universe"
    table_name = "universe_data"

    def load(self, df: pd.DataFrame, session) -> int:
        self._validate(df, UNIVERSE_COLS[:2])
        return self._append(df, session)
