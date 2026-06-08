"""
import_csv_data.py
==================
从本地 CSV 文件批量导入真实 A 股数据到 DolphinDB

数据源目录：/mnt/c/Users/dengl/raw_data/data_for_pytrader/

支持的数据集（可用 --step 单独运行）：
  1. setup_db    重建/清空数据库表
  2. trade_cal   交易日历（stk_exch_calendar/trade_calendar.csv）
  3. stock_info  股票基本信息（market_symbols/astock_symbols.csv）
  4. index_quote 指数行情（index_market_data/*.csv）
  5. universe    指数历史成分（index_component/*_component_weight.csv）
  6. industry    行业分类（industry_class/sw_industry.csv）
  7. daily_quote 日频行情（daily/YYYYMMDD.csv，按日期批量读取）
  8. indicators  估值/市值/换手率等衍生指标（indicators_by_date/YYYYMMDD.csv）

断点续传：进度保存在 data/csv_import_progress.json

用法：
    # 全量导入（建议首次运行）
    python import_csv_data.py

    # 单步运行
    python import_csv_data.py --step trade_cal
    python import_csv_data.py --step daily_quote
    python import_csv_data.py --step indicators

    # 自定义日期范围（daily_quote / indicators 用）
    python import_csv_data.py --step daily_quote --start 20200101 --end 20241122
    python import_csv_data.py --step indicators --start 20200101 --end 20241122

    # 强制从头重建
    python import_csv_data.py --force

    # 指定数据源目录
    python import_csv_data.py --csv-root /mnt/c/Users/dengl/raw_data/data_for_pytrader
"""

import argparse
import json
import logging
import sys
from pathlib import Path

import dolphindb as ddb
import numpy as np
import pandas as pd

# ── 路径配置 ──────────────────────────────────────────────────────────────────
_SCRIPT_DIR = Path(__file__).parent
_PROJECT_ROOT = _SCRIPT_DIR.parents[1]   # 05_data_import → scripts → ddb_quant
_PROGRESS_FILE = _PROJECT_ROOT / "data" / "csv_import_progress.json"
_DEFAULT_CSV_ROOT = Path("/mnt/c/Users/dengl/raw_data/data_for_pytrader")

if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

# ── 日志 ──────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("import_csv")

# ── 常量 ──────────────────────────────────────────────────────────────────────
BATCH_SIZE = 200_000   # DDB 写入批量（行数）

# 要导入的指数代码（index_quote 和 universe 步骤）
INDEX_CODES = ["000016", "000300", "000852", "000905"]
INDEX_SYMBOL_MAP = {
    "000016": "000016.IDX",
    "000300": "000300.IDX",
    "000852": "000852.IDX",
    "000905": "000905.IDX",
}

STEPS = ["setup_db", "trade_cal", "stock_info", "index_quote",
         "universe", "industry", "daily_quote", "indicators"]


# ═══════════════════════════════════════════════════════════════════════════════
# 进度管理
# ═══════════════════════════════════════════════════════════════════════════════

class Progress:
    def __init__(self, path: Path):
        self._path = path
        self._data: dict = self._load()

    def _load(self) -> dict:
        if self._path.exists():
            try:
                return json.loads(self._path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def _save(self):
        self._path.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def is_done(self, key: str) -> bool:
        return self._data.get(key) == "done"

    def mark_done(self, key: str):
        self._data[key] = "done"
        self._save()

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def set(self, key: str, value):
        self._data[key] = value
        self._save()

    def reset(self):
        self._data = {}
        if self._path.exists():
            self._path.unlink()


# ═══════════════════════════════════════════════════════════════════════════════
# DDB 工具
# ═══════════════════════════════════════════════════════════════════════════════

def connect_ddb(host: str, port: int, user: str, pwd: str) -> ddb.session:
    s = ddb.session()
    s.connect(host, port, user, pwd)
    log.info(f"Connected to DolphinDB {host}:{port}")
    return s


def ddb_append(session, db_path: str, table_name: str, df: pd.DataFrame) -> int:
    """分批写入 DDB DFS 表，返回写入行数。"""
    if df.empty:
        return 0
    df2 = df.copy()
    for col in df2.select_dtypes(include="category").columns:
        df2[col] = df2[col].astype(str)

    total = len(df2)
    n_batches = (total + BATCH_SIZE - 1) // BATCH_SIZE
    written = 0
    for i in range(n_batches):
        chunk = df2.iloc[i * BATCH_SIZE: (i + 1) * BATCH_SIZE]
        session.upload({"etl_chunk": chunk})
        session.run(f"loadTable('{db_path}', '{table_name}').append!(etl_chunk)")
        session.run("undef('etl_chunk', VAR)")
        written += len(chunk)
    return written


def ddb_truncate(session, db_path: str, table_name: str):
    try:
        session.run(f"truncate('{db_path}', '{table_name}')")
        log.info(f"  Truncated {db_path}/{table_name}")
    except Exception as e:
        log.warning(f"  Truncate {db_path}/{table_name} failed: {e}")


def print_summary(session):
    tables = [
        ("dfs://market",    "daily_quote"),
        ("dfs://market",    "index_quote"),
        ("dfs://market",    "stock_indicators"),
        ("dfs://base",      "trade_cal"),
        ("dfs://base",      "industry"),
        ("dfs://base_info", "stock_info"),
        ("dfs://universe",  "universe_data"),
    ]
    log.info("─" * 55)
    log.info("Table Row Counts:")
    for db_path, tbl in tables:
        try:
            n = session.run(
                f"select count(*) from loadTable('{db_path}', '{tbl}')"
            )
            count = int(n.values[0][0])
            log.info(f"  {db_path}/{tbl}: {count:,}")
        except Exception as e:
            log.warning(f"  {db_path}/{tbl}: {e}")
    log.info("─" * 55)


# ═══════════════════════════════════════════════════════════════════════════════
# Step 1: 清表
# ═══════════════════════════════════════════════════════════════════════════════

def step_setup_db(session):
    log.info("=== Step 1: Clearing tables ===")
    for db_path, tbl in [
        ("dfs://market",    "daily_quote"),
        ("dfs://market",    "index_quote"),
        ("dfs://market",    "stock_indicators"),
        ("dfs://base",      "trade_cal"),
        ("dfs://base",      "industry"),
        ("dfs://base",      "mktcap"),
        ("dfs://base_info", "stock_info"),
        ("dfs://universe",  "universe_data"),
    ]:
        ddb_truncate(session, db_path, tbl)
    log.info("All tables cleared.")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 2: 交易日历
# ═══════════════════════════════════════════════════════════════════════════════

def step_trade_cal(session, progress: Progress, csv_root: Path):
    log.info("=== Step 2: Trade Calendar ===")
    if progress.is_done("trade_cal"):
        log.info("  Already done, skipping.")
        return

    cal_file = csv_root / "stk_exch_calendar" / "trade_calendar.csv"
    df = pd.read_csv(cal_file, dtype=str)

    # 列名：TRADE_DAYS，格式 YYYYMMDD，有重复行
    df.columns = [c.strip() for c in df.columns]
    date_col = df.columns[0]
    df["date"] = pd.to_datetime(df[date_col].str.strip(), format="%Y%m%d", errors="coerce")
    df = df.dropna(subset=["date"]).drop_duplicates("date").sort_values("date")
    df["is_trade_day"] = True
    out = df[["date", "is_trade_day"]].reset_index(drop=True)

    written = ddb_append(session, "dfs://base", "trade_cal", out)
    log.info(f"  trade_cal: {written:,} rows  "
             f"({out['date'].min().date()} ~ {out['date'].max().date()})")
    progress.mark_done("trade_cal")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 3: 股票基本信息
# ═══════════════════════════════════════════════════════════════════════════════

def step_stock_info(session, progress: Progress, csv_root: Path):
    log.info("=== Step 3: Stock Info ===")
    if progress.is_done("stock_info"):
        log.info("  Already done, skipping.")
        return

    sym_file = csv_root / "market_symbols" / "astock_symbols.csv"
    df = pd.read_csv(sym_file, dtype=str)
    # 列: S_INFO_WINDCODE, S_INFO_NAME, S_INFO_EXCHMARKET,
    #     S_INFO_LISTBOARDNAME, S_INFO_LISTDATE, S_INFO_DELISTDATE
    df = df.rename(columns={
        "S_INFO_WINDCODE":    "symbol",
        "S_INFO_NAME":        "name",
        "S_INFO_EXCHMARKET":  "exchange",
        "S_INFO_LISTDATE":    "list_date",
        "S_INFO_DELISTDATE":  "delist_date",
    })

    # 交易所名称标准化：SSE→SH, SZSE→SZ
    df["exchange"] = df["exchange"].map({"SSE": "SH", "SZSE": "SZ"}).fillna(df["exchange"])

    # 日期类型
    for col in ["list_date", "delist_date"]:
        df[col] = pd.to_datetime(df[col], format="%Y%m%d", errors="coerce").dt.normalize()

    # 补齐缺失列
    df["sw1"] = ""
    df["mktcap_class"] = ""

    out = df[["symbol", "name", "exchange", "list_date", "delist_date",
              "sw1", "mktcap_class"]].drop_duplicates("symbol").reset_index(drop=True)

    written = ddb_append(session, "dfs://base_info", "stock_info", out)
    log.info(f"  stock_info: {written:,} stocks")
    progress.mark_done("stock_info")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 4: 指数行情
# ═══════════════════════════════════════════════════════════════════════════════

def step_index_quote(session, progress: Progress, csv_root: Path):
    log.info("=== Step 4: Index Quotes ===")
    if progress.is_done("index_quote"):
        log.info("  Already done, skipping.")
        return

    idx_dir = csv_root / "index_market_data"
    parts = []

    for code in INDEX_CODES:
        # 尝试 .SH 和 .SZ 两种后缀
        for suffix in [".SH", ".SZ"]:
            f = idx_dir / f"{code}{suffix}.csv"
            if f.exists():
                df = pd.read_csv(f, dtype=str)
                break
        else:
            log.warning(f"  {code}: file not found in {idx_dir}")
            continue

        # 列: S_INFO_WINDCODE, TRADE_DT, S_DQ_OPEN, S_DQ_HIGH, S_DQ_LOW,
        #     S_DQ_CLOSE, S_DQ_VOLUME, S_DQ_AMOUNT
        df = df.rename(columns={
            "S_INFO_WINDCODE": "symbol",
            "TRADE_DT":        "date",
            "S_DQ_OPEN":       "open",
            "S_DQ_CLOSE":      "close",
            "S_DQ_VOLUME":     "volume",
            "S_DQ_AMOUNT":     "amount",
        })
        df["symbol"] = INDEX_SYMBOL_MAP.get(code, code + ".IDX")
        df["date"] = pd.to_datetime(df["date"].astype(str), format="%Y%m%d", errors="coerce")
        df = df.dropna(subset=["date"])
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(np.int64)
        for col in ["open", "close", "amount"]:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float64)

        out_cols = ["date", "symbol", "open", "close", "volume", "amount"]
        parts.append(df[out_cols])
        log.info(f"  {code}: {len(df):,} rows")

    if parts:
        result = pd.concat(parts, ignore_index=True).sort_values(["symbol", "date"])
        written = ddb_append(session, "dfs://market", "index_quote", result)
        log.info(f"  index_quote total: {written:,} rows")
        progress.mark_done("index_quote")
    else:
        log.error("  No index data loaded!")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 5: 指数历史成分（universe）
# ═══════════════════════════════════════════════════════════════════════════════

def step_universe(session, progress: Progress, csv_root: Path):
    """
    从 index_component/*_component_weight.csv 导入历史成分股。

    列: S_INFO_WINDCODE(指数), S_CON_WINDCODE(成分股), TRADE_DT, I_WEIGHT(权重%)
    """
    log.info("=== Step 5: Universe (Historical Constituents) ===")
    if progress.is_done("universe"):
        log.info("  Already done, skipping.")
        return

    comp_dir = csv_root / "index_component"
    parts = []

    file_map = {
        "000016": "000016_component_weight.csv",
        "000300": "000300_component_weight.csv",
        "000852": "000852_component_weight.csv",
        "000905": "000905_component_weight.csv",
    }

    for code, fname in file_map.items():
        f = comp_dir / fname
        if not f.exists():
            log.warning(f"  {fname} not found, skipping")
            continue

        log.info(f"  Reading {fname} ...")
        # 先读表头确认权重列名（000016 用 WEIGHT，其余用 I_WEIGHT）
        header = pd.read_csv(f, nrows=0).columns.tolist()
        weight_col = "I_WEIGHT" if "I_WEIGHT" in header else "WEIGHT"
        usecols = ["TRADE_DT", "S_CON_WINDCODE", weight_col]
        df = pd.read_csv(f, usecols=usecols,
                         dtype={"TRADE_DT": str, "S_CON_WINDCODE": str, weight_col: str})

        df = df.rename(columns={
            "TRADE_DT":       "date",
            "S_CON_WINDCODE": "symbol",
            weight_col:       "weight",
        })
        df["date"] = pd.to_datetime(df["date"].astype(str), format="%Y%m%d", errors="coerce")
        df = df.dropna(subset=["date", "symbol"])
        df["weight"] = pd.to_numeric(df["weight"], errors="coerce").fillna(0.0) / 100.0
        df["univ_name"] = code
        parts.append(df[["date", "symbol", "weight", "univ_name"]])
        log.info(f"  {code}: {len(df):,} rows  "
                 f"({df['date'].min().date()} ~ {df['date'].max().date()})")

    if not parts:
        log.error("  No universe data loaded!")
        return

    result = pd.concat(parts, ignore_index=True)
    written = ddb_append(session, "dfs://universe", "universe_data", result)
    log.info(f"  universe_data total: {written:,} rows")
    progress.mark_done("universe")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 6: 行业分类（申万）
# ═══════════════════════════════════════════════════════════════════════════════

def step_industry(session, progress: Progress, csv_root: Path):
    """
    从 industry_class/sw_industry.csv 导入申万行业分类历史。

    列: S_INFO_WINDCODE, SW_IND_CODE, ENTRY_DT, REMOVE_DT, INDUSTRIESNAME, LEVELNUM
    只取 LEVELNUM=4（最细粒度的一级行业映射）的记录，
    并展开为日频快照写入 dfs://base/industry。
    """
    log.info("=== Step 6: Industry Classification ===")
    if progress.is_done("industry"):
        log.info("  Already done, skipping.")
        return

    sw_file = csv_root / "industry_class" / "sw_industry.csv"
    df = pd.read_csv(sw_file, dtype=str)
    df = df.rename(columns={
        "S_INFO_WINDCODE": "symbol",
        "SW_IND_CODE":     "sw_code",
        "ENTRY_DT":        "entry_dt",
        "REMOVE_DT":       "remove_dt",
        "INDUSTRIESNAME":  "sw1",
        "LEVELNUM":        "level",
    })

    # 只保留一级行业（level=4 是申万行业的粗分级，通常对应一级名称）
    # 去重保留最新的一条（以 remove_dt 为空的记录为准）
    df["entry_dt"] = pd.to_datetime(df["entry_dt"], format="%Y%m%d", errors="coerce")
    df["remove_dt"] = pd.to_datetime(df["remove_dt"], format="%Y%m%d", errors="coerce")

    # 取当前有效记录（remove_dt 为空）作为快照
    current = df[df["remove_dt"].isna()].copy()
    current = current.drop_duplicates("symbol", keep="last")

    # 构造一个单日快照（以 entry_dt 作为 date）
    # industry 表结构: date, symbol, sw1, sw2, wind1, zx1
    today = pd.Timestamp.today().normalize()
    current["date"] = today
    current["sw2"] = ""
    current["wind1"] = ""
    current["zx1"] = ""

    out = current[["date", "symbol", "sw1", "sw2", "wind1", "zx1"]].reset_index(drop=True)

    written = ddb_append(session, "dfs://base", "industry", out)
    log.info(f"  industry: {written:,} stock-industry mappings")
    progress.mark_done("industry")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 7: 日频行情（核心，从 daily/ 按日期文件批量读取）
# ═══════════════════════════════════════════════════════════════════════════════

def step_daily_quote(
    session,
    progress: Progress,
    csv_root: Path,
    start: str,
    end: str,
    flush_every: int = 20,
):
    """
    从 daily/YYYYMMDD.csv 批量读取日频行情写入 DDB。

    每个文件包含全市场当日所有股票数据，约1700行。
    每 flush_every 个文件合并一次写入 DDB（默认20个文件 ≈ 3万行/批）。

    断点续传：记录已处理的最后一个日期文件名。

    CSV 列映射：
      symbol        → symbol      (直接用，格式已是 000001.SZ)
      trade_date    → date        (YYYYMMDD → DATE)
      adj_open      → open        (前复权开盘价)
      adj_high      → high
      adj_low       → low
      adj_close     → close
      volume_lots×100 → volume    (手→股)
      amount_1k×1000  → amount    (千元→元)
      avg_price     → vwap
      adj_factor    → adjfactor
    """
    log.info(f"=== Step 7: Daily Quotes ({start} ~ {end}) ===")

    daily_dir = csv_root / "daily"
    all_files = sorted(daily_dir.glob("*.csv"))

    # 过滤日期范围
    def file_date(f: Path) -> str:
        return f.stem  # 文件名就是 YYYYMMDD

    files = [f for f in all_files if start <= file_date(f) <= end]
    log.info(f"  Found {len(files)} date files in range")

    if not files:
        log.error("  No files found in date range!")
        return

    # 断点续传：跳过已完成的日期
    done_set: set[str] = set(progress.get("daily_quote_done_dates", []))
    pending = [f for f in files if file_date(f) not in done_set]
    log.info(f"  Already done: {len(done_set)} dates, Remaining: {len(pending)}")

    buffer: list[pd.DataFrame] = []
    total = len(pending)

    def _flush(force: bool = False):
        nonlocal buffer
        if not buffer:
            return
        if not force and len(buffer) < flush_every:
            return
        batch_df = pd.concat(buffer, ignore_index=True)
        written = ddb_append(session, "dfs://market", "daily_quote", batch_df)
        log.info(f"    [flush] {written:,} rows written to DDB")
        buffer = []

    for idx, f in enumerate(pending, 1):
        date_str = file_date(f)
        try:
            df = pd.read_csv(f, dtype=str, low_memory=False)
        except Exception as e:
            log.warning(f"  [{idx}/{total}] {date_str}: read failed - {e}")
            continue

        # ── 字段清洗 ──────────────────────────────────────────────
        df["date"] = pd.to_datetime(date_str, format="%Y%m%d")
        # 使用前复权价格（adj_* 列），直接构造输出列，避免列名冲突
        df["open"]      = pd.to_numeric(df["adj_open"],  errors="coerce").astype(np.float64)
        df["high"]      = pd.to_numeric(df["adj_high"],  errors="coerce").astype(np.float64)
        df["low"]       = pd.to_numeric(df["adj_low"],   errors="coerce").astype(np.float64)
        df["close"]     = pd.to_numeric(df["adj_close"], errors="coerce").astype(np.float64)
        df["adjfactor"] = pd.to_numeric(df["adj_factor"],errors="coerce").astype(np.float64)
        df["vwap"]      = pd.to_numeric(df["avg_price"], errors="coerce").astype(np.float64)
        # volume: 手→股（×100）
        df["volume"] = (
            pd.to_numeric(df["volume_lots"], errors="coerce").fillna(0) * 100
        ).astype(np.int64)
        # amount: 千元→元（×1000）
        df["amount"] = (
            pd.to_numeric(df["amount_1k"], errors="coerce").fillna(0) * 1000
        ).astype(np.float64)

        out_cols = ["date", "symbol", "open", "high", "low", "close",
                    "volume", "amount", "vwap", "adjfactor"]
        # 只保留 A 股（.SZ / .SH 结尾）
        mask = df["symbol"].str.endswith((".SZ", ".SH"), na=False)
        out = df.loc[mask, out_cols].dropna(subset=["symbol", "date"])

        buffer.append(out)
        done_set.add(date_str)

        if idx % flush_every == 0 or idx == total:
            log.info(f"  [{idx}/{total}] last date: {date_str}  buffer: {len(buffer)} files")

        # 每 flush_every 文件保存一次进度并 flush
        progress.set("daily_quote_done_dates", list(done_set))
        _flush()

    # 最终 flush
    _flush(force=True)

    log.info(f"  daily_quote complete: {len(done_set)} dates processed")
    if len(done_set) == len(files):
        progress.mark_done("daily_quote")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 8: 估值/市值/换手率指标（indicators_by_date/YYYYMMDD.csv）
# ═══════════════════════════════════════════════════════════════════════════════

# 保留的 Wind 字段 → 目标列名
_IND_COL_MAP = {
    "S_VAL_MV":                      "total_mv",        # 总市值（万元）
    "S_DQ_MV":                       "float_mv",        # 流通市值（万元）
    "S_VAL_PE_TTM":                  "pe_ttm",          # PE(TTM)
    "S_VAL_PB_NEW":                  "pb",              # PB(最新)
    "S_VAL_PS_TTM":                  "ps_ttm",          # PS(TTM)
    "S_DQ_TURN":                     "turnover",        # 换手率(%)
    "S_DQ_FREETURNOVER":             "free_turnover",   # 自由流通换手率(%)
    "TOT_SHR_TODAY":                 "shares_total",    # 总股本（万股）
    "FLOAT_A_SHR_TODAY":             "shares_float",    # 流通A股（万股）
    "NET_PROFIT_PARENT_COMP_TTM":    "net_profit_ttm",  # 归母净利润TTM（元）
    "NET_ASSETS_TODAY":              "net_assets",      # 净资产（元）
    "OPER_REV_TTM":                  "oper_rev_ttm",    # 营业收入TTM（元）
    "UP_DOWN_LIMIT_STATUS":          "limit_status",    # 涨跌停状态(0=正常,1=涨停,-1=跌停)
}

_IND_FLOAT_COLS = [
    "total_mv", "float_mv", "pe_ttm", "pb", "ps_ttm",
    "turnover", "free_turnover", "shares_total", "shares_float",
    "net_profit_ttm", "net_assets", "oper_rev_ttm",
]
_IND_INT_COLS = ["limit_status"]


def _ensure_indicators_table(session):
    """若 stock_indicators 表不存在则创建（与 dfs://market 同库，继承 TSDB 引擎）。"""
    script = """
if (!existsTable("dfs://market", "stock_indicators")) {
    db = database("dfs://market")
    schema = table(
        1:0,
        `date`symbol`total_mv`float_mv`pe_ttm`pb`ps_ttm`turnover`free_turnover`shares_total`shares_float`net_profit_ttm`net_assets`oper_rev_ttm`limit_status,
        [DATE, SYMBOL, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, DOUBLE, INT]
    )
    db.createPartitionedTable(schema, `stock_indicators, `date`symbol, , `symbol`date, LAST)
    print("stock_indicators table created")
} else {
    print("stock_indicators table already exists")
}
"""
    result = session.run(script)
    log.info(f"  {result}")


def step_indicators(
    session,
    progress: Progress,
    csv_root: Path,
    start: str,
    end: str,
    flush_every: int = 20,
):
    """
    从 indicators_by_date/YYYYMMDD.csv 批量读取估值/市值/换手率指标写入 DDB。

    数据来源：Wind API，字段包括 PE/PB/PS、市值、换手率、股本、净利润、净资产等。
    目标表：dfs://market/stock_indicators
    分区：与 daily_quote 相同（COMPO: MONTH(date) × HASH(symbol,10)）

    断点续传：记录已处理的最后一个日期文件名。
    """
    log.info(f"=== Step 8: Stock Indicators ({start} ~ {end}) ===")

    ind_dir = csv_root / "indicators_by_date"
    if not ind_dir.exists():
        log.error(f"  Directory not found: {ind_dir}")
        return

    _ensure_indicators_table(session)

    all_files = sorted(ind_dir.glob("*.csv"))
    files = [f for f in all_files if start <= f.stem <= end]
    log.info(f"  Found {len(files)} date files in range")

    if not files:
        log.error("  No files found in date range!")
        return

    done_set: set[str] = set(progress.get("indicators_done_dates", []))
    pending = [f for f in files if f.stem not in done_set]
    log.info(f"  Already done: {len(done_set)} dates, Remaining: {len(pending)}")

    buffer: list[pd.DataFrame] = []
    total = len(pending)

    def _flush(force: bool = False):
        nonlocal buffer
        if not buffer:
            return
        if not force and len(buffer) < flush_every:
            return
        batch_df = pd.concat(buffer, ignore_index=True)
        written = ddb_append(session, "dfs://market", "stock_indicators", batch_df)
        log.info(f"    [flush] {written:,} rows written to stock_indicators")
        buffer = []

    for idx, f in enumerate(pending, 1):
        date_str = f.stem
        try:
            df = pd.read_csv(f, dtype=str, low_memory=False)
        except Exception as e:
            log.warning(f"  [{idx}/{total}] {date_str}: read failed - {e}")
            continue

        # 只保留目标列（过滤 CSV 中存在的字段）
        src_cols = [c for c in _IND_COL_MAP if c in df.columns]
        if not src_cols:
            log.warning(f"  [{idx}/{total}] {date_str}: no recognized columns, skip")
            continue

        # 股票代码 & 日期
        df = df.rename(columns={"S_INFO_WINDCODE": "symbol"})
        df["date"] = pd.to_datetime(date_str, format="%Y%m%d")

        # 只保留 A 股
        mask = df["symbol"].str.endswith((".SZ", ".SH"), na=False)
        df = df.loc[mask].copy()

        # 重命名并转换类型
        df = df.rename(columns=_IND_COL_MAP)
        for col in _IND_FLOAT_COLS:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float64)
            else:
                df[col] = np.nan
        for col in _IND_INT_COLS:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(np.int32)
            else:
                df[col] = np.int32(0)

        out_cols = ["date", "symbol"] + _IND_FLOAT_COLS + _IND_INT_COLS
        out = df[out_cols].dropna(subset=["symbol", "date"]).reset_index(drop=True)

        buffer.append(out)
        done_set.add(date_str)

        if idx % flush_every == 0 or idx == total:
            log.info(f"  [{idx}/{total}] last date: {date_str}  buffer: {len(buffer)} files")

        progress.set("indicators_done_dates", list(done_set))
        _flush()

    _flush(force=True)

    log.info(f"  indicators complete: {len(done_set)} dates processed")
    if len(done_set) == len(files):
        progress.mark_done("indicators")


# ═══════════════════════════════════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="DDB-Quant 本地 CSV 数据导入工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--step", choices=STEPS, help="仅运行指定步骤")
    parser.add_argument("--start", default="20100104", help="daily_quote 起始日期 YYYYMMDD（默认 20100104）")
    parser.add_argument("--end",   default="20241122", help="daily_quote 截止日期 YYYYMMDD（默认 20241122）")
    parser.add_argument("--force", action="store_true", help="强制重建（清空进度 + truncate 所有表）")
    parser.add_argument("--csv-root", default=str(_DEFAULT_CSV_ROOT),
                        help=f"CSV 数据源根目录（默认 {_DEFAULT_CSV_ROOT}）")
    parser.add_argument("--flush-every", type=int, default=20,
                        help="daily_quote: 每处理多少个日期文件 flush 一次（默认 20）")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8848)
    parser.add_argument("--user", default="admin")
    parser.add_argument("--pwd",  default="123456")
    args = parser.parse_args()

    csv_root = Path(args.csv_root)
    if not csv_root.exists():
        log.error(f"CSV root not found: {csv_root}")
        sys.exit(1)

    log.info(f"DDB-Quant CSV Import  [{args.start} ~ {args.end}]")
    log.info(f"CSV root: {csv_root}")
    log.info(f"Target DDB: {args.host}:{args.port}")

    progress = Progress(_PROGRESS_FILE)
    if args.force:
        log.info("--force: resetting all progress")
        progress.reset()
        progress = Progress(_PROGRESS_FILE)

    session = connect_ddb(args.host, args.port, args.user, args.pwd)

    try:
        run = args.step  # None = 全部

        if run in (None, "setup_db") and (args.force or run == "setup_db"):
            step_setup_db(session)

        if run in (None, "trade_cal"):
            step_trade_cal(session, progress, csv_root)

        if run in (None, "stock_info"):
            step_stock_info(session, progress, csv_root)

        if run in (None, "index_quote"):
            step_index_quote(session, progress, csv_root)

        if run in (None, "universe"):
            step_universe(session, progress, csv_root)

        if run in (None, "industry"):
            step_industry(session, progress, csv_root)

        if run in (None, "daily_quote"):
            step_daily_quote(
                session, progress, csv_root,
                start=args.start,
                end=args.end,
                flush_every=args.flush_every,
            )

        if run in (None, "indicators"):
            step_indicators(
                session, progress, csv_root,
                start=args.start,
                end=args.end,
                flush_every=args.flush_every,
            )

        log.info("=== Import Complete ===")
        print_summary(session)

    finally:
        try:
            session.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
