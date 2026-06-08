"""
transformers/trade_cal.py
交易日历数据清洗

输入：AkShare tool_trade_date_hist_sina 返回的 DataFrame
输出：严格对齐 TRADE_CAL_COLS 的 DataFrame

处理步骤：
1. 提取日期列并标准化为 datetime64
2. 按 fetch_start / fetch_end 范围过滤（从 df.attrs 读取）
3. 添加 is_trade_day = True（所有返回行都是交易日）
4. 输出列对齐 TRADE_CAL_COLS
"""

import logging

import pandas as pd

from schema_mapping import TRADE_CAL_RENAME, TRADE_CAL_COLS

log = logging.getLogger(__name__)


def transform(
    raw_df: pd.DataFrame,
    source: str = "akshare",
    start: str | None = None,
    end: str | None = None,
) -> pd.DataFrame:
    """
    清洗交易日历数据。

    Args:
        raw_df:  原始 DataFrame
        source:  数据源标识
        start:   过滤起始日期 YYYY-MM-DD（优先于 df.attrs）
        end:     过滤截止日期 YYYY-MM-DD

    Returns:
        对齐 TRADE_CAL_COLS 的 DataFrame，每行代表一个交易日
    """
    if raw_df.empty:
        return _empty_df()

    df = raw_df.copy()

    if source == "akshare":
        # AkShare 返回列：trade_date（字符串 YYYY-MM-DD）
        # tool_trade_date_hist_sina 返回的列可能是 "trade_date" 或第一列
        if "trade_date" in df.columns:
            df = df.rename(columns=TRADE_CAL_RENAME)
        else:
            # 取第一列作为日期
            df = df.rename(columns={df.columns[0]: "date"})
    else:
        # SQL / DDB 已有标准列名
        df.columns = [c.lower() for c in df.columns]
        if "trade_date" in df.columns:
            df = df.rename(columns={"trade_date": "date"})
        elif "trade_dt" in df.columns:
            df = df.rename(columns={"trade_dt": "date"})

    df["date"] = pd.to_datetime(df["date"]).dt.normalize()

    # 日期范围过滤
    _start = start or raw_df.attrs.get("fetch_start")
    _end = end or raw_df.attrs.get("fetch_end")
    if _start:
        df = df[df["date"] >= pd.Timestamp(_start)]
    if _end:
        df = df[df["date"] <= pd.Timestamp(_end)]

    df["is_trade_day"] = True

    result = df[TRADE_CAL_COLS].drop_duplicates("date").sort_values("date").reset_index(drop=True)
    log.info(f"[trade_cal] transform complete: {len(result)} trade days")
    return result


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=TRADE_CAL_COLS)
