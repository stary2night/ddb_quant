"""
transformers/ — 数据清洗层（source 无关）

每个模块是纯函数：transform(raw_df, **params) -> pd.DataFrame
"""
from . import (
    daily_quote,
    index_quote,
    stock_info,
    mktcap,
    industry,
    universe,
    trade_cal,
)

__all__ = [
    "daily_quote",
    "index_quote",
    "stock_info",
    "mktcap",
    "industry",
    "universe",
    "trade_cal",
]
