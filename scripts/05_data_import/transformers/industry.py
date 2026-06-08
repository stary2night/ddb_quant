"""
transformers/industry.py
行业分类数据清洗

输入：AkShare board / SQL 返回的 DataFrame
输出：严格对齐 INDUSTRY_COLS 的 DataFrame

AkShare 只提供申万一级（sw1），sw2/wind1/zx1 填 NaN。
Wind SQL 提供完整四级分类。
"""

import logging
from datetime import date

import numpy as np
import pandas as pd

from schema_mapping import INDUSTRY_COLS, add_exchange_suffix

log = logging.getLogger(__name__)


def transform(
    raw_df: pd.DataFrame,
    source: str = "akshare",
    as_of_date: str | None = None,
) -> pd.DataFrame:
    """
    清洗行业分类数据。

    Args:
        raw_df:      原始 DataFrame
        source:      数据源标识
        as_of_date:  分类日期（AkShare 为快照，日期需外部传入）

    Returns:
        对齐 INDUSTRY_COLS 的 DataFrame
    """
    if raw_df.empty:
        return _empty_df()

    df = raw_df.copy()

    if source == "akshare":
        df = _transform_akshare(df, as_of_date)
    else:
        df = _transform_sql(df)

    # symbol 格式统一
    df["symbol"] = df["symbol"].astype(str).apply(
        lambda s: s if "." in s else add_exchange_suffix(s)
    )

    # 日期标准化
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()

    # 补齐缺失列
    for col in INDUSTRY_COLS:
        if col not in df.columns:
            df[col] = np.nan

    # 字符串列填 NaN → 空字符串更友好
    for col in ["sw1", "sw2", "wind1", "zx1"]:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)

    result = df[INDUSTRY_COLS].reset_index(drop=True)
    log.info(f"[industry] transform complete: {len(result)} rows")
    return result


def _transform_akshare(df: pd.DataFrame, as_of_date: str | None) -> pd.DataFrame:
    """
    AkShare stock_board_industry_cons_em 返回：
    - 代码/股票代码, 名称, _sw1（transformer 追加）
    只有 sw1，其余填 NaN。
    """
    rename = {
        "代码": "symbol",
        "股票代码": "symbol",
    }
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

    # _sw1 是 fetch 时追加的行业标签
    if "_sw1" in df.columns:
        df["sw1"] = df["_sw1"]
    else:
        df["sw1"] = np.nan

    # 其他分类级别 AkShare 不提供
    df["sw2"] = np.nan
    df["wind1"] = np.nan
    df["zx1"] = np.nan

    # 日期：快照当日
    snap_date = as_of_date or df.attrs.get("fetch_as_of") or date.today().isoformat()
    df["date"] = pd.Timestamp(snap_date)
    return df


def _transform_sql(df: pd.DataFrame) -> pd.DataFrame:
    """Wind 行业分类字段标准化（需根据实际 table schema 调整）。"""
    wind_rename = {
        "S_INFO_WINDCODE": "symbol",
        "ENTRY_DT": "date",
        "INDUSTRIESNAME": "sw1",
    }
    df = df.rename(columns={k: v for k, v in wind_rename.items() if k in df.columns})
    df.columns = [c.lower() for c in df.columns]
    return df


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=INDUSTRY_COLS)
