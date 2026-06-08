"""
import_real_data.py
====================
一键导入真实 A 股数据到 DolphinDB

执行步骤（可用 --step 单独运行）：
  1. setup_db    重建数据库表（删除 mock 数据）
  2. trade_cal   导入交易日历（2015-至今）
  3. stock_info  导入股票基本信息（全 A 股）
  4. index_quote 导入指数行情（沪深300/500/1000/50）
  5. universe    导入指数成分（沪深300/500/1000/50）
  6. daily_quote 逐股导入日频行情（CSI300+500+1000 成分股）

断点续传：进度保存在 data/import_progress.json，重启后自动跳过已完成股票。

用法示例：
    # 完整导入（推荐首次运行）
    python import_real_data.py

    # 仅运行某一步
    python import_real_data.py --step trade_cal
    python import_real_data.py --step daily_quote

    # 强制从头重建（清空所有表）
    python import_real_data.py --force

    # 自定义日期范围（默认 2020-01-01 到今天）
    python import_real_data.py --start 2018-01-01 --end 2024-12-31

    # 指定 DDB 连接
    python import_real_data.py --host 192.168.1.10 --port 8848
"""

import argparse
import json
import logging
import sys
import time
from datetime import date, datetime
from pathlib import Path

import dolphindb as ddb
import numpy as np
import pandas as pd

# ── 路径配置 ──────────────────────────────────────────────────────────────────
_SCRIPT_DIR = Path(__file__).parent
_PROJECT_ROOT = _SCRIPT_DIR.parents[1]   # 05_data_import → scripts → ddb_quant
_PROGRESS_FILE = _PROJECT_ROOT / "data" / "import_progress.json"
_CACHE_DIR = _PROJECT_ROOT / "data" / "raw_cache"
_CACHE_DIR.mkdir(parents=True, exist_ok=True)

# 将本包目录加入 sys.path
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

# ── 日志配置 ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("import_real")

# ── 常量 ──────────────────────────────────────────────────────────────────────
INDEX_CODES = ["000300", "000905", "000852", "000016"]   # 沪深300/中证500/中证1000/上证50
INDEX_SYMBOL_MAP = {
    "000300": "000300.IDX",
    "000905": "000905.IDX",
    "000852": "000852.IDX",
    "000016": "000016.IDX",
}
RATE_LIMIT = 0.35   # AkShare 请求间隔（秒）
BATCH_SIZE = 50_000  # DDB 写入批量


# ═══════════════════════════════════════════════════════════════════════════════
# 进度管理
# ═══════════════════════════════════════════════════════════════════════════════

class Progress:
    """JSON 文件进度管理，支持断点续传。"""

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
        self._path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")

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
# DDB 工具函数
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
    total = len(df)
    df2 = df.copy()
    # category → str（SDK 约束）
    for col in df2.select_dtypes(include="category").columns:
        df2[col] = df2[col].astype(str)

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
    """清空 DFS 表数据（truncate）。签名：truncate(dbUrl, tableName)"""
    try:
        session.run(f"truncate('{db_path}', '{table_name}')")
        log.info(f"  Truncated {db_path}/{table_name}")
    except Exception as e:
        log.warning(f"  Truncate {db_path}/{table_name} failed: {e}")


def add_exchange_suffix(code: str) -> str:
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return code + ".SH"
    return code + ".SZ"


# ═══════════════════════════════════════════════════════════════════════════════
# Step 1: 重建数据库（可选，force 模式用）
# ═══════════════════════════════════════════════════════════════════════════════

def step_setup_db(session, force: bool):
    """清空所有业务表数据（保留 schema）。"""
    log.info("=== Step 1: Clearing tables ===")
    tables = [
        ("dfs://market", "daily_quote"),
        ("dfs://market", "index_quote"),
        ("dfs://base", "trade_cal"),
        ("dfs://base", "industry"),
        ("dfs://base", "mktcap"),
        ("dfs://base_info", "stock_info"),
        ("dfs://universe", "universe_data"),
    ]
    for db_path, tbl in tables:
        ddb_truncate(session, db_path, tbl)
    log.info("All tables cleared.")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 2: 交易日历
# ═══════════════════════════════════════════════════════════════════════════════

def step_trade_cal(session, progress: Progress, start: str, end: str):
    log.info("=== Step 2: Trade Calendar ===")
    if progress.is_done("trade_cal"):
        log.info("  Already done, skipping.")
        return

    import akshare as ak
    df = ak.tool_trade_date_hist_sina()
    time.sleep(RATE_LIMIT)

    # 过滤日期范围并构造 is_trade_day 列
    df.columns = ["date"]
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df["date"] >= start) & (df["date"] <= end)].copy()
    df["is_trade_day"] = True
    df = df.sort_values("date").reset_index(drop=True)

    written = ddb_append(session, "dfs://base", "trade_cal", df)
    log.info(f"  trade_cal: {written} rows written ({df['date'].min().date()} ~ {df['date'].max().date()})")
    progress.mark_done("trade_cal")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 3: 股票基本信息
# ═══════════════════════════════════════════════════════════════════════════════

def step_stock_info(session, progress: Progress) -> list[str]:
    """
    导入股票基本信息，返回全 A 股代码列表（带后缀）。
    优先 stock_info_a_code_name，失败降级 stock_zh_a_spot_em。
    """
    log.info("=== Step 3: Stock Info ===")

    import akshare as ak

    # 尝试获取股票列表
    raw_df = None
    src = None
    try:
        raw_df = ak.stock_info_a_code_name()
        time.sleep(RATE_LIMIT)
        if raw_df is not None and not raw_df.empty:
            src = "code_name"
            log.info(f"  Got {len(raw_df)} stocks from stock_info_a_code_name")
    except Exception as e:
        log.warning(f"  stock_info_a_code_name failed: {e}")

    if raw_df is None or raw_df.empty:
        log.info("  Falling back to stock_zh_a_spot_em...")
        raw_df = ak.stock_zh_a_spot_em()
        time.sleep(RATE_LIMIT)
        src = "spot_em"
        log.info(f"  Got {len(raw_df)} stocks from stock_zh_a_spot_em")

    # 构建 stock_info DataFrame
    if src == "code_name":
        df = raw_df.rename(columns={"code": "symbol", "name": "name"})
    else:
        df = raw_df.rename(columns={"代码": "symbol", "名称": "name"})

    df["symbol"] = df["symbol"].astype(str).apply(
        lambda s: s if "." in s else add_exchange_suffix(s)
    )
    df["exchange"] = df["symbol"].apply(lambda s: s.split(".")[-1])
    for col in ["list_date", "delist_date"]:
        df[col] = pd.NaT
    for col in ["sw1", "mktcap_class"]:
        df[col] = ""

    cols = ["symbol", "name", "exchange", "list_date", "delist_date", "sw1", "mktcap_class"]
    df = df[cols].drop_duplicates("symbol").reset_index(drop=True)

    # 保存缓存
    cache_path = _CACHE_DIR / "stock_info.parquet"
    df.to_parquet(cache_path, index=False)
    log.info(f"  Cached stock list to {cache_path}")

    if not progress.is_done("stock_info"):
        written = ddb_append(session, "dfs://base_info", "stock_info", df)
        log.info(f"  stock_info: {written} rows written")
        progress.mark_done("stock_info")
    else:
        log.info("  stock_info already loaded, loading symbol list from cache.")

    return df["symbol"].tolist()


# ═══════════════════════════════════════════════════════════════════════════════
# Step 4: 指数行情
# ═══════════════════════════════════════════════════════════════════════════════

def step_index_quote(session, progress: Progress, start: str, end: str):
    log.info("=== Step 4: Index Quotes ===")
    if progress.is_done("index_quote"):
        log.info("  Already done, skipping.")
        return

    import akshare as ak
    start_fmt = start.replace("-", "")
    end_fmt = end.replace("-", "")

    parts = []
    for code in INDEX_CODES:
        try:
            df = ak.index_zh_a_hist(
                symbol=code, period="daily",
                start_date=start_fmt, end_date=end_fmt
            )
            time.sleep(RATE_LIMIT)
            if df is not None and not df.empty:
                # 列名: 日期, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率
                df = df.rename(columns={
                    "日期": "date", "开盘": "open", "收盘": "close",
                    "最高": "high", "最低": "low",
                    "成交量": "volume", "成交额": "amount",
                })
                df["symbol"] = INDEX_SYMBOL_MAP.get(code, code + ".IDX")
                df["date"] = pd.to_datetime(df["date"])
                df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(np.int64)
                for col in ["open", "close", "high", "low", "amount"]:
                    df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float64)
                parts.append(df[["date", "symbol", "open", "close", "volume", "amount"]])
                log.info(f"  {code}: {len(df)} rows")
        except Exception as e:
            log.warning(f"  index {code} failed: {e}")

    if parts:
        result = pd.concat(parts, ignore_index=True).sort_values(["symbol", "date"])
        written = ddb_append(session, "dfs://market", "index_quote", result)
        log.info(f"  index_quote: {written} rows written")
        progress.mark_done("index_quote")
    else:
        log.error("  No index data fetched!")


# ═══════════════════════════════════════════════════════════════════════════════
# Step 5: 指数成分（universe）
# ═══════════════════════════════════════════════════════════════════════════════

def step_universe(session, progress: Progress, end: str) -> list[str]:
    """
    导入指数成分，返回需要下载日频行情的股票代码列表（去重后带后缀）。
    AkShare 只有当前期成分，以 end 日期作为快照日期写入。
    """
    log.info("=== Step 5: Universe (Index Constituents) ===")

    import akshare as ak

    cache_path = _CACHE_DIR / "universe.parquet"

    if not progress.is_done("universe"):
        parts = []
        for code in INDEX_CODES:
            try:
                df = ak.index_stock_cons_weight_csindex(symbol=code)
                time.sleep(RATE_LIMIT)
                if df is not None and not df.empty:
                    # 列: 日期, 指数代码, 指数名称, ..., 成分券代码, 成分券名称, ..., 权重
                    sym_col = "成分券代码"
                    wt_col = "权重"
                    if sym_col not in df.columns:
                        log.warning(f"  {code}: unexpected columns {df.columns.tolist()}")
                        continue
                    sub = pd.DataFrame({
                        "date": pd.to_datetime(end),
                        "symbol": df[sym_col].astype(str).apply(add_exchange_suffix),
                        "weight": pd.to_numeric(df[wt_col], errors="coerce").fillna(0.0) / 100.0,
                        "univ_name": code,
                    })
                    parts.append(sub)
                    log.info(f"  {code}: {len(sub)} constituents")
            except Exception as e:
                log.warning(f"  universe {code} failed: {e}")

        if not parts:
            log.error("  No universe data fetched!")
            return []

        result = pd.concat(parts, ignore_index=True)
        result.to_parquet(cache_path, index=False)

        written = ddb_append(session, "dfs://universe", "universe_data", result)
        log.info(f"  universe_data: {written} rows written")
        progress.mark_done("universe")
    else:
        log.info("  Already done, loading from cache.")
        result = pd.read_parquet(cache_path)

    # 返回去重的成分股代码列表
    symbols = result["symbol"].unique().tolist()
    log.info(f"  Total unique constituent stocks: {len(symbols)}")
    return symbols


# ═══════════════════════════════════════════════════════════════════════════════
# Step 6: 日频行情（逐股下载，断点续传）
# ═══════════════════════════════════════════════════════════════════════════════

def step_daily_quote(
    session,
    progress: Progress,
    symbols: list[str],
    start: str,
    end: str,
    batch_flush: int = 50,
):
    """
    逐股下载前复权日频行情并批量写入。

    断点续传逻辑：
    - 进度文件记录已完成的股票列表
    - 每下载 batch_flush 只股票就 flush 一次到 DDB
    """
    log.info(f"=== Step 6: Daily Quotes ({len(symbols)} stocks, {start} ~ {end}) ===")

    import akshare as ak

    start_fmt = start.replace("-", "")
    end_fmt = end.replace("-", "")

    done_set: set[str] = set(progress.get("daily_quote_done", []))
    pending = [s for s in symbols if s not in done_set]
    log.info(f"  Already done: {len(done_set)}, Remaining: {len(pending)}")

    buffer: list[pd.DataFrame] = []

    def _flush(force: bool = False):
        nonlocal buffer
        if not buffer:
            return
        if not force and len(buffer) < batch_flush:
            return
        batch_df = pd.concat(buffer, ignore_index=True)
        written = ddb_append(session, "dfs://market", "daily_quote", batch_df)
        log.info(f"  [flush] {written} rows written to DDB")
        buffer = []

    total = len(pending)
    errors: list[str] = []

    for idx, sym in enumerate(pending, 1):
        raw_code = sym.split(".")[0]
        try:
            df = ak.stock_zh_a_hist(
                symbol=raw_code,
                period="daily",
                start_date=start_fmt,
                end_date=end_fmt,
                adjust="qfq",
            )
            time.sleep(RATE_LIMIT)

            if df is None or df.empty:
                log.debug(f"  [{idx}/{total}] {sym}: empty response")
                done_set.add(sym)
                progress.set("daily_quote_done", list(done_set))
                continue

            # 列名: 日期, 股票代码, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率
            df = df.rename(columns={
                "日期": "date", "开盘": "open", "收盘": "close",
                "最高": "high", "最低": "low",
                "成交量": "volume", "成交额": "amount",
            })
            df["symbol"] = sym
            df["date"] = pd.to_datetime(df["date"])
            df["volume"] = (
                pd.to_numeric(df["volume"], errors="coerce").fillna(0) * 100
            ).astype(np.int64)  # 手→股
            for col in ["open", "high", "low", "close", "amount"]:
                df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float64)

            # VWAP
            vol = df["volume"].replace(0, np.nan)
            df["vwap"] = df["amount"] / vol
            suspended = df["volume"] == 0
            df.loc[suspended, "vwap"] = (
                df.loc[suspended, "open"] + df.loc[suspended, "close"]
            ) / 2

            df["adjfactor"] = 1.0  # AkShare qfq 无独立复权因子

            out_cols = ["date", "symbol", "open", "high", "low", "close",
                        "volume", "amount", "vwap", "adjfactor"]
            buffer.append(df[out_cols])
            done_set.add(sym)

            if idx % 10 == 0 or idx == total:
                log.info(f"  [{idx}/{total}] {sym}: {len(df)} rows  (errors: {len(errors)})")

            # 每 batch_flush 只 flush 一次
            progress.set("daily_quote_done", list(done_set))
            _flush()

        except Exception as e:
            log.warning(f"  [{idx}/{total}] {sym}: FAILED - {e}")
            errors.append(sym)
            time.sleep(1.0)  # 出错后多等一秒

    # 最终 flush
    _flush(force=True)

    log.info(f"  daily_quote complete: {len(done_set)} stocks, {len(errors)} errors")
    if errors:
        log.warning(f"  Failed stocks: {errors[:20]}{'...' if len(errors)>20 else ''}")

    if len(errors) == 0:
        progress.mark_done("daily_quote")


# ═══════════════════════════════════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════════════════════════════════

STEPS = ["setup_db", "trade_cal", "stock_info", "index_quote", "universe", "daily_quote"]


def main():
    parser = argparse.ArgumentParser(
        description="DDB-Quant 真实 A 股数据导入工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--step", choices=STEPS, help="仅运行指定步骤")
    parser.add_argument("--start", default="2020-01-01", help="数据起始日期（默认 2020-01-01）")
    parser.add_argument("--end", default=date.today().isoformat(), help="数据截止日期（默认今日）")
    parser.add_argument("--force", action="store_true", help="强制重建（清空进度并 truncate 所有表）")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8848)
    parser.add_argument("--user", default="admin")
    parser.add_argument("--pwd", default="123456")
    parser.add_argument(
        "--batch-flush", type=int, default=50,
        help="每下载多少只股票后 flush 一次到 DDB（默认 50）"
    )
    args = parser.parse_args()

    log.info(f"DDB-Quant Real Data Import  [{args.start} ~ {args.end}]")
    log.info(f"Target: {args.host}:{args.port}")

    # 进度管理
    progress = Progress(_PROGRESS_FILE)
    if args.force:
        log.info("--force: resetting all progress")
        progress.reset()
        progress = Progress(_PROGRESS_FILE)

    # 连接 DDB
    session = connect_ddb(args.host, args.port, args.user, args.pwd)

    try:
        run_step = args.step  # None = 全部

        # Step 1: 重建（force 模式或显式指定 setup_db）
        if run_step in (None, "setup_db") and (args.force or run_step == "setup_db"):
            step_setup_db(session, args.force)

        # Step 2: 交易日历
        if run_step in (None, "trade_cal"):
            step_trade_cal(session, progress, args.start, args.end)

        # Step 3: 股票基本信息
        all_symbols: list[str] = []
        if run_step in (None, "stock_info"):
            all_symbols = step_stock_info(session, progress)
        elif progress.is_done("stock_info"):
            cache_path = _CACHE_DIR / "stock_info.parquet"
            if cache_path.exists():
                all_symbols = pd.read_parquet(cache_path)["symbol"].tolist()

        # Step 4: 指数行情
        if run_step in (None, "index_quote"):
            step_index_quote(session, progress, args.start, args.end)

        # Step 5: 指数成分
        constituent_symbols: list[str] = []
        if run_step in (None, "universe"):
            constituent_symbols = step_universe(session, progress, args.end)
        elif progress.is_done("universe"):
            cache_path = _CACHE_DIR / "universe.parquet"
            if cache_path.exists():
                constituent_symbols = pd.read_parquet(cache_path)["symbol"].unique().tolist()

        # Step 6: 日频行情
        if run_step in (None, "daily_quote"):
            # 下载范围：成分股（优先）；若未成功获取成分则用全部 A 股
            dl_symbols = constituent_symbols if constituent_symbols else all_symbols
            if not dl_symbols:
                log.error("No symbols to download! Run stock_info and universe steps first.")
                sys.exit(1)
            step_daily_quote(
                session, progress, dl_symbols,
                args.start, args.end,
                batch_flush=args.batch_flush,
            )

        log.info("=== Import Complete ===")
        _print_summary(session)

    finally:
        try:
            session.close()
        except Exception:
            pass


def _print_summary(session):
    """打印各表行数统计。"""
    tables = [
        ("dfs://market", "daily_quote"),
        ("dfs://market", "index_quote"),
        ("dfs://base", "trade_cal"),
        ("dfs://base_info", "stock_info"),
        ("dfs://universe", "universe_data"),
    ]
    log.info("─" * 50)
    log.info("Table Row Counts:")
    for db_path, tbl in tables:
        try:
            n = session.run(f"select count(*) from loadTable('{db_path}', '{tbl}')")
            count = n.values[0][0] if hasattr(n, "values") else n
            log.info(f"  {db_path}/{tbl}: {count:,} rows")
        except Exception as e:
            log.warning(f"  {db_path}/{tbl}: error - {e}")
    log.info("─" * 50)


if __name__ == "__main__":
    main()
