"""
transformers/daily_quote.py
日频行情数据清洗

输入：AkShare / SQL / DDB 返回的原始 DataFrame
输出：严格对齐 DAILY_QUOTE_COLS 的 DataFrame

处理步骤：
1. 重命名列（DAILY_QUOTE_RENAME）
2. 添加交易所后缀（add_exchange_suffix）
3. volume 单位：手 → 股（×100，仅 AkShare）
4. VWAP 计算：amount / volume，volume=0 时用 (open+close)/2
5. adjfactor 默认填 1.0（若 source 未提供）
6. 保留停牌行（volume=0），不删除
7. 输出列严格对齐 DAILY_QUOTE_COLS
"""

import logging
from typing import Literal

import numpy as np
import pandas as pd

from schema_mapping import (
    DAILY_QUOTE_RENAME,
    DAILY_QUOTE_COLS,
    add_exchange_suffix,
)

log = logging.getLogger(__name__)


def transform(
    raw_df: pd.DataFrame,
    source: str = "akshare",
    volume_unit: Literal["shares", "lots"] = "lots",
) -> pd.DataFrame:
    """
    清洗日频行情数据。

    Args:
        raw_df:      原始 DataFrame（含 source 原始列名）
        source:      数据源标识（影响列名映射和单位处理）
        volume_unit: "lots"=手（AkShare）需乘以100；"shares"=股（SQL/DDB）不转换

    Returns:
        对齐 DAILY_QUOTE_COLS 的 DataFrame
    """
    if raw_df.empty:
        return _empty_df()

    df = raw_df.copy()

    # Step 1: 重命名（AkShare 中文列名 → 英文）
    if source == "akshare":
        df = df.rename(columns=DAILY_QUOTE_RENAME)
        # AkShare 行情数据中 symbol 来自 _raw_symbol 列
        if "_raw_symbol" in df.columns:
            df["symbol"] = df["_raw_symbol"].astype(str).apply(add_exchange_suffix)
        elif "股票代码" in df.columns:
            df["symbol"] = df["股票代码"].astype(str).apply(add_exchange_suffix)
    else:
        # SQL / DDB：假设已有英文列名，但需标准化
        df = _normalize_sql_columns(df)

    # Step 2: 日期类型标准化
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()

    # Step 3: volume 单位转换（手 → 股）
    if volume_unit == "lots":
        df["volume"] = (df["volume"] * 100).astype(np.int64)

    # Step 4: VWAP 计算
    if "vwap" not in df.columns or df["vwap"].isna().all():
        vol = df["volume"].replace(0, np.nan)
        df["vwap"] = df["amount"] / vol
        # volume=0 的停牌行用 (open+close)/2
        suspended = df["volume"] == 0
        df.loc[suspended, "vwap"] = (df.loc[suspended, "open"] + df.loc[suspended, "close"]) / 2

    # Step 5: adjfactor 默认 1.0
    if "adjfactor" not in df.columns:
        df["adjfactor"] = 1.0
    else:
        df["adjfactor"] = df["adjfactor"].fillna(1.0)

    # Step 6: 数值类型
    for col in ["open", "high", "low", "close", "vwap", "adjfactor", "amount"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float64)

    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(np.int64)

    # Step 7: 输出列对齐（保留停牌行）
    missing_cols = [c for c in DAILY_QUOTE_COLS if c not in df.columns]
    if missing_cols:
        log.warning(f"[daily_quote] missing columns after transform: {missing_cols}")
        for col in missing_cols:
            df[col] = np.nan

    result = df[DAILY_QUOTE_COLS].reset_index(drop=True)
    log.info(f"[daily_quote] transform complete: {len(result)} rows")
    return result


def _normalize_sql_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Wind SQL 字段名标准化（大写 → 小写，Wind 字段名 → 标准名）。"""
    # Wind AShareEODPrices 字段映射
    wind_rename = {
        "S_INFO_WINDCODE": "symbol",
        "TRADE_DT": "date",
        "S_DQ_OPEN": "open",
        "S_DQ_HIGH": "high",
        "S_DQ_LOW": "low",
        "S_DQ_CLOSE": "close",
        "S_DQ_VOLUME": "volume",
        "S_DQ_AMOUNT": "amount",
        "S_DQ_AVGPRICE": "vwap",
        "S_DQ_ADJFACTOR": "adjfactor",
    }
    df = df.rename(columns={k: v for k, v in wind_rename.items() if k in df.columns})
    # 统一小写
    df.columns = [c.lower() for c in df.columns]
    return df


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=DAILY_QUOTE_COLS)
