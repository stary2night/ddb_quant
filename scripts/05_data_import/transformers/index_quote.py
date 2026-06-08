"""
transformers/index_quote.py
指数行情数据清洗

输入：AkShare / SQL / DDB 返回的原始 DataFrame
输出：严格对齐 INDEX_QUOTE_COLS 的 DataFrame
"""

import logging

import numpy as np
import pandas as pd

from schema_mapping import (
    INDEX_QUOTE_RENAME,
    INDEX_QUOTE_COLS,
    INDEX_SYMBOL_MAP,
)

log = logging.getLogger(__name__)


def transform(
    raw_df: pd.DataFrame,
    source: str = "akshare",
) -> pd.DataFrame:
    """
    清洗指数行情数据。

    Args:
        raw_df:  原始 DataFrame
        source:  数据源标识

    Returns:
        对齐 INDEX_QUOTE_COLS 的 DataFrame
    """
    if raw_df.empty:
        return _empty_df()

    df = raw_df.copy()

    if source == "akshare":
        df = df.rename(columns=INDEX_QUOTE_RENAME)
        # symbol 来自 _index_code 列，转为 DDB IDX 格式
        if "_index_code" in df.columns:
            df["symbol"] = df["_index_code"].astype(str).map(
                lambda c: INDEX_SYMBOL_MAP.get(c, f"{c}.IDX")
            )
    else:
        df = _normalize_sql_columns(df)

    # 日期标准化
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()

    # 数值类型
    for col in ["open", "close", "amount"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float64)

    if "volume" in df.columns:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(np.int64)

    # 补齐缺失列
    for col in INDEX_QUOTE_COLS:
        if col not in df.columns:
            df[col] = np.nan
            log.warning(f"[index_quote] missing column '{col}', filled with NaN")

    result = df[INDEX_QUOTE_COLS].reset_index(drop=True)
    log.info(f"[index_quote] transform complete: {len(result)} rows")
    return result


def _normalize_sql_columns(df: pd.DataFrame) -> pd.DataFrame:
    wind_rename = {
        "S_INFO_WINDCODE": "symbol",
        "TRADE_DT": "date",
        "S_DQ_OPEN": "open",
        "S_DQ_CLOSE": "close",
        "S_DQ_VOLUME": "volume",
        "S_DQ_AMOUNT": "amount",
    }
    df = df.rename(columns={k: v for k, v in wind_rename.items() if k in df.columns})
    df.columns = [c.lower() for c in df.columns]
    return df


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=INDEX_QUOTE_COLS)
