"""
DDB-Quant: 字段名/类型映射表
AkShare 原始列名 → DolphinDB 目标 schema 列名
"""

# ── 日频行情：stock_zh_a_hist (前复权) ────────────────────────────────────────
# AkShare 返回列: 日期, 股票代码, 开盘, 收盘, 最高, 最低, 成交量, 成交额,
#                振幅, 涨跌幅, 涨跌额, 换手率
DAILY_QUOTE_RENAME = {
    "日期":   "date",
    "开盘":   "open",
    "收盘":   "close",
    "最高":   "high",
    "最低":   "low",
    "成交量": "volume",    # 单位：手（100股）→ 写入时乘以 100 转换为股
    "成交额": "amount",    # 单位：元
}
DAILY_QUOTE_COLS = ["date", "symbol", "open", "high", "low", "close",
                    "volume", "amount", "vwap", "adjfactor"]

# ── 指数行情：index_zh_a_hist ─────────────────────────────────────────────────
INDEX_QUOTE_RENAME = {
    "日期":   "date",
    "开盘":   "open",
    "收盘":   "close",
    "最高":   "high",
    "最低":   "low",
    "成交量": "volume",
    "成交额": "amount",
}
INDEX_QUOTE_COLS = ["date", "symbol", "open", "close", "volume", "amount"]

# ── 市值：stock_zh_a_spot_em ──────────────────────────────────────────────────
# AkShare spot 只有当日快照，历史市值用 close * shares_total 近似
MKTCAP_COLS = ["date", "symbol", "total_mv", "float_mv", "shares_total"]

# ── 交易日历：tool_trade_date_hist_sina ────────────────────────────────────────
TRADE_CAL_RENAME = {
    "trade_date": "date",
}
TRADE_CAL_COLS = ["date", "is_trade_day"]

# ── 股票基本信息 ──────────────────────────────────────────────────────────────
STOCK_INFO_COLS = ["symbol", "name", "exchange", "list_date",
                   "delist_date", "sw1", "mktcap_class"]

# ── 行业分类 ──────────────────────────────────────────────────────────────────
INDUSTRY_COLS = ["date", "symbol", "sw1", "sw2", "wind1", "zx1"]

# ── 证券池（指数成分） ────────────────────────────────────────────────────────
UNIVERSE_COLS = ["date", "symbol", "weight", "univ_name"]

# ── 指数代码映射：内部名称 → AkShare 代码 ─────────────────────────────────────
INDEX_CODE_MAP = {
    "CSI300":   "000300",   # 沪深300
    "CSI500":   "000905",   # 中证500
    "CSI1000":  "000852",   # 中证1000
    "SSE50":    "000016",   # 上证50
}

# ── 指数 DDB symbol 名称 ──────────────────────────────────────────────────────
INDEX_SYMBOL_MAP = {
    "000300": "000300.IDX",
    "000905": "000905.IDX",
    "000852": "000852.IDX",
    "000016": "000016.IDX",
}

# ── 交易所代码后缀 ────────────────────────────────────────────────────────────
# AkShare 返回 6 位数字代码，需要加后缀
# 上交所：600xxx, 601xxx, 603xxx, 605xxx, 688xxx → .SH
# 深交所：000xxx, 001xxx, 002xxx, 003xxx, 300xxx → .SZ
def add_exchange_suffix(code: str) -> str:
    """将 6 位股票代码转为带交易所后缀的格式（000001 → 000001.SZ）"""
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return code + ".SH"
    else:
        return code + ".SZ"

def strip_exchange_suffix(symbol: str) -> str:
    """去掉交易所后缀（000001.SZ → 000001）"""
    return symbol.split(".")[0]
