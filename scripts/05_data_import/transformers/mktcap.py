"""
transformers/mktcap.py
市值数据清洗

输入：AkShare spot / SQL / DDB 返回的 DataFrame
输出：严格对齐 MKTCAP_COLS 的 DataFrame

AkShare spot 接口返回当日快照（total_mv 单位：万元），需转换为元。
Wind SQL 直接返回历史日频数据（AShareEODDerivativeIndicator）。
"""

import logging

import numpy as np
import pandas as pd

from schema_mapping import MKTCAP_COLS, add_exchange_suffix

log = logging.getLogger(__name__)


def transform(
    raw_df: pd.DataFrame,
    source: str = "akshare",
    as_of_date: str | None = None,
) -> pd.DataFrame:
    """
    清洗市值数据。

    Args:
        raw_df:      原始 DataFrame
        source:      数据源标识
        as_of_date:  当日日期（AkShare spot 无 date 列时使用）

    Returns:
        对齐 MKTCAP_COLS 的 DataFrame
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

    # 数值类型
    for col in ["total_mv", "float_mv"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float64)

    if "shares_total" in df.columns:
        df["shares_total"] = pd.to_numeric(df["shares_total"], errors="coerce").fillna(0).astype(np.int64)

    # 补齐缺失列
    for col in MKTCAP_COLS:
        if col not in df.columns:
            df[col] = np.nan
            log.warning(f"[mktcap] missing column '{col}', filled with NaN")

    result = df[MKTCAP_COLS].reset_index(drop=True)
    log.info(f"[mktcap] transform complete: {len(result)} rows")
    return result


def _transform_akshare(df: pd.DataFrame, as_of_date: str | None) -> pd.DataFrame:
    """
    AkShare stock_zh_a_spot_em 返回的当日快照字段映射。
    total_mv 单位：万元 → 转为元（×10000）。
    """
    rename = {
        "代码": "symbol",
        "总市值": "total_mv",
        "流通市值": "float_mv",
    }
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

    # 单位转换：万元 → 元
    for col in ["total_mv", "float_mv"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce") * 10_000

    # 补 date
    snap = as_of_date or df.attrs.get("fetch_end") or pd.Timestamp.today().strftime("%Y-%m-%d")
    df["date"] = pd.Timestamp(snap)

    # shares_total：AkShare spot 无此字段，填 0
    df["shares_total"] = 0
    return df


def _transform_sql(df: pd.DataFrame) -> pd.DataFrame:
    """Wind AShareEODDerivativeIndicator 字段标准化。"""
    wind_rename = {
        "S_INFO_WINDCODE": "symbol",
        "TRADE_DT": "date",
        "S_VAL_MV": "total_mv",          # 总市值（万元）
        "S_DQ_MV": "float_mv",           # 流通市值（万元）
        "TOT_SHR_TODAY": "shares_total", # 总股本
    }
    df = df.rename(columns={k: v for k, v in wind_rename.items() if k in df.columns})
    df.columns = [c.lower() for c in df.columns]

    # Wind 市值单位：万元 → 元
    for col in ["total_mv", "float_mv"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce") * 10_000
    return df


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=MKTCAP_COLS)
