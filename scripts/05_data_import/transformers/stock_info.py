"""
transformers/stock_info.py
股票基本信息数据清洗

输入：AkShare stock_info_a_code_name / SQL 返回的 DataFrame
输出：严格对齐 STOCK_INFO_COLS 的 DataFrame
"""

import logging

import numpy as np
import pandas as pd

from schema_mapping import STOCK_INFO_COLS, add_exchange_suffix

log = logging.getLogger(__name__)


def transform(
    raw_df: pd.DataFrame,
    source: str = "akshare",
) -> pd.DataFrame:
    """
    清洗股票基本信息数据。

    Args:
        raw_df:  原始 DataFrame
        source:  数据源标识

    Returns:
        对齐 STOCK_INFO_COLS 的 DataFrame
    """
    if raw_df.empty:
        return _empty_df()

    df = raw_df.copy()

    if source == "akshare":
        df = _transform_akshare(df)
    else:
        df = _transform_sql(df)

    # 统一 symbol 格式（确保有后缀）
    if "symbol" in df.columns:
        df["symbol"] = df["symbol"].astype(str).apply(
            lambda s: s if "." in s else add_exchange_suffix(s)
        )

    # exchange：从 symbol 后缀推断
    if "exchange" not in df.columns or df["exchange"].isna().all():
        df["exchange"] = df["symbol"].apply(
            lambda s: s.split(".")[-1] if "." in s else ""
        )

    # 日期类型
    for col in ["list_date", "delist_date"]:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce").dt.normalize()
        else:
            df[col] = pd.NaT

    # 补齐缺失列
    for col in STOCK_INFO_COLS:
        if col not in df.columns:
            df[col] = np.nan

    result = df[STOCK_INFO_COLS].drop_duplicates("symbol").reset_index(drop=True)
    log.info(f"[stock_info] transform complete: {len(result)} stocks")
    return result


def _transform_akshare(df: pd.DataFrame) -> pd.DataFrame:
    """
    AkShare 两种接口处理：
      - stock_info_a_code_name：返回 code, name
      - stock_zh_a_spot_em（降级）：返回 代码, 名称, 总市值 等
    """
    src = df.attrs.get("_stock_info_source", "code_name")
    if src == "spot_em":
        # 东方财富实时行情列名
        rename = {"代码": "symbol", "名称": "name", "总市值": "_total_mv"}
        df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})
    else:
        # stock_info_a_code_name
        rename = {"code": "symbol", "name": "name"}
        df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})
    # 基础接口均缺少 list_date 等字段，留空由上层补 NaN
    return df


def _transform_sql(df: pd.DataFrame) -> pd.DataFrame:
    """Wind AShareDescription 字段标准化。"""
    wind_rename = {
        "S_INFO_WINDCODE": "symbol",
        "S_INFO_NAME": "name",
        "S_INFO_EXCHMARKET": "exchange",
        "S_INFO_LISTDATE": "list_date",
        "S_INFO_DELISTDATE": "delist_date",
        "SW1": "sw1",
    }
    df = df.rename(columns={k: v for k, v in wind_rename.items() if k in df.columns})
    df.columns = [c.lower() for c in df.columns]
    return df


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=STOCK_INFO_COLS)
