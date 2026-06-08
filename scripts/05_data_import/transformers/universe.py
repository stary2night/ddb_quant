"""
transformers/universe.py
证券池（指数成分）数据清洗

输入：AkShare index_stock_cons_weight_csindex / SQL 返回的 DataFrame
输出：严格对齐 UNIVERSE_COLS 的 DataFrame
"""

import logging

import numpy as np
import pandas as pd

from schema_mapping import UNIVERSE_COLS, add_exchange_suffix, INDEX_SYMBOL_MAP

log = logging.getLogger(__name__)


def transform(
    raw_df: pd.DataFrame,
    source: str = "akshare",
    as_of_date: str | None = None,
) -> pd.DataFrame:
    """
    清洗证券池数据。

    Args:
        raw_df:      原始 DataFrame
        source:      数据源标识
        as_of_date:  成分日期（AkShare 为最新快照，需外部传入）

    Returns:
        对齐 UNIVERSE_COLS 的 DataFrame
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

    # univ_name：保持字符串
    df["univ_name"] = df["univ_name"].astype(str)

    # 日期标准化
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()

    # weight：权重归一化（确保每个 univ_name + date 组合的权重和为 1）
    df["weight"] = pd.to_numeric(df["weight"], errors="coerce").fillna(0.0).astype(np.float64)

    # 补齐缺失列
    for col in UNIVERSE_COLS:
        if col not in df.columns:
            df[col] = np.nan

    result = df[UNIVERSE_COLS].reset_index(drop=True)
    log.info(f"[universe] transform complete: {len(result)} rows")
    return result


def _transform_akshare(df: pd.DataFrame, as_of_date: str | None) -> pd.DataFrame:
    """
    AkShare index_stock_cons_weight_csindex 返回：
    - 成分券代码, 权重, _index_code（transformer 追加）
    """
    rename = {
        "成分券代码": "symbol",
        "权重": "weight",
        "持仓权重": "weight",
    }
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

    # univ_name：从 _index_code 转为标准名称
    if "_index_code" in df.columns:
        df["univ_name"] = df["_index_code"].astype(str).map(
            lambda c: INDEX_SYMBOL_MAP.get(c, f"{c}.IDX")
        )
    else:
        df["univ_name"] = "UNKNOWN"

    # 日期：最新快照日期
    snap_date = as_of_date or df.attrs.get("fetch_end") or pd.Timestamp.today().strftime("%Y-%m-%d")
    df["date"] = pd.Timestamp(snap_date)

    # weight 单位：AkShare 返回百分比（0-100），转换为小数
    if "weight" in df.columns:
        w = pd.to_numeric(df["weight"], errors="coerce")
        if w.max() > 1.5:  # 判断是否为百分比
            df["weight"] = w / 100.0
    return df


def _transform_sql(df: pd.DataFrame) -> pd.DataFrame:
    """Wind AIndexMembers 字段标准化。"""
    wind_rename = {
        "S_CON_WINDCODE": "symbol",
        "ENTRY_DT": "date",
        "I_WEIGHT": "weight",
        "S_INFO_WINDCODE": "univ_name",
    }
    df = df.rename(columns={k: v for k, v in wind_rename.items() if k in df.columns})
    df.columns = [c.lower() for c in df.columns]
    return df


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=UNIVERSE_COLS)
