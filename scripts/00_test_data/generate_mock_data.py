"""
DDB-Quant: 模拟数据生成脚本（Python 版本）
用 Python 生成数据后上传到 DolphinDB，完全避开 DolphinDB 脚本语法限制

运行方式：
    python generate_mock_data.py [--host localhost] [--port 8848]
"""

import argparse
import time
import numpy as np
import pandas as pd
import dolphindb as ddb


# ── 参数 ─────────────────────────────────────────────────────────────────────
parser = argparse.ArgumentParser()
parser.add_argument("--host", default="localhost")
parser.add_argument("--port", type=int, default=8848)
parser.add_argument("--user", default="admin")
parser.add_argument("--pwd",  default="123456")
parser.add_argument("--n_stocks", type=int, default=500)
parser.add_argument("--start", default="2019-01-01")
parser.add_argument("--end",   default="2023-12-31")
args = parser.parse_args()

N_STOCKS   = args.n_stocks
START_DATE = pd.Timestamp(args.start)
END_DATE   = pd.Timestamp(args.end)

print("=" * 60)
print(f"DDB-Quant: 生成模拟数据（Python 版）")
print(f"股票数: {N_STOCKS} | 期间: {START_DATE.date()} ~ {END_DATE.date()}")
print("=" * 60)

t0 = time.time()

# ── 连接 DolphinDB ────────────────────────────────────────────────────────────
s = ddb.session()
s.connect(args.host, args.port, args.user, args.pwd)
print(f"已连接 DolphinDB {args.host}:{args.port}")


# ──────────────────────────────────────────────────────────────────────────────
# Step 1: 生成交易日历（排除周六日）
# ──────────────────────────────────────────────────────────────────────────────
print("\n[1/8] 生成交易日历...")
all_days = pd.date_range(START_DATE, END_DATE, freq="D")
trade_days = all_days[all_days.dayofweek < 5]  # 0=Mon ... 4=Fri
n_trade = len(trade_days)
print(f"  生成交易日 {n_trade} 个")

trade_cal_df = pd.DataFrame({
    "date":         trade_days,          # datetime64[ns] → DDB DATE
    "is_trade_day": [True] * n_trade,
})


# ──────────────────────────────────────────────────────────────────────────────
# Step 2: 股票基础信息
# ──────────────────────────────────────────────────────────────────────────────
print("\n[2/8] 生成股票基础信息...")
n_sz = min(N_STOCKS, 300)
n_sh = N_STOCKS - n_sz

sz_codes = [f"{i:06d}.SZ" for i in range(1, n_sz + 1)]
sh_codes = [f"{600001 + i:06d}.SH" for i in range(n_sh)]
symbols = sz_codes + sh_codes

SW1_LIST = [
    "银行", "非银金融", "房地产", "建筑装饰", "建筑材料",
    "钢铁", "有色金属", "煤炭", "石油石化", "电力设备",
    "国防军工", "计算机", "电子", "通信", "传媒",
    "医药生物", "食品饮料", "农林牧渔", "纺织服装", "轻工制造",
    "机械设备", "汽车", "交通运输", "商贸零售", "社会服务",
    "综合", "公用事业", "环保",
]
n_ind = len(SW1_LIST)

list_dates_dt = pd.date_range("2014-01-01", periods=N_STOCKS,
                               freq=pd.tseries.offsets.Day(int(365 * 5 / N_STOCKS)))
mktcap_classes = (["large"] * (N_STOCKS // 3) +
                  ["mid"]   * (N_STOCKS // 3) +
                  ["small"] * (N_STOCKS - 2 * (N_STOCKS // 3)))

stock_info_df = pd.DataFrame({
    "symbol":       pd.array(symbols, dtype="category"),   # → DDB SYMBOL
    "name":         [f"股票{i:04d}" for i in range(1, N_STOCKS + 1)],
    "exchange":     ["SZ"] * n_sz + ["SH"] * n_sh,
    "list_date":    list_dates_dt,                         # datetime64[ns] → DDB DATE
    "delist_date":  pd.array([pd.NaT] * N_STOCKS, dtype="datetime64[ns]"),
    "sw1":          [SW1_LIST[i % n_ind] for i in range(N_STOCKS)],
    "mktcap_class": mktcap_classes,
})
print(f"  生成股票 {N_STOCKS} 只")


# ──────────────────────────────────────────────────────────────────────────────
# Step 3: 日频行情（GBM）
# ──────────────────────────────────────────────────────────────────────────────
print("\n[3/8] 生成日频行情（GBM）...")
np.random.seed(42)
n_days = n_trade

init_prices    = 5.0 + np.random.uniform(0, 145, N_STOCKS)
daily_sigmas   = (0.15 + np.random.uniform(0, 0.35, N_STOCKS)) / np.sqrt(252)
market_factor  = np.random.normal(0, 0.01, n_days)
ind_factors    = np.random.normal(0, 0.008, (n_days, n_ind))

# 股本（用于市值）
shares = np.where(
    np.array(mktcap_classes) == "large",
    np.random.randint(int(5e8), int(2e9), N_STOCKS),
    np.where(
        np.array(mktcap_classes) == "mid",
        np.random.randint(int(1e8), int(5e8), N_STOCKS),
        np.random.randint(int(1e7), int(1e8), N_STOCKS),
    )
)

all_rows = []
for i in range(N_STOCKS):
    if i % 100 == 0:
        print(f"    进度: {i}/{N_STOCKS}")

    ind_idx     = i % n_ind
    sigma       = daily_sigmas[i]
    idio_ret    = np.random.normal(0, sigma * 0.7, n_days)
    combined    = market_factor * 0.5 + ind_factors[:, ind_idx] * 0.3 + idio_ret

    prices      = init_prices[i] * np.cumprod(np.exp(combined))
    open_p      = prices * (1 + np.random.normal(0, sigma * 0.3, n_days))
    high_p      = np.maximum(open_p, prices) * (1 + np.abs(np.random.normal(0, sigma * 0.5, n_days)))
    low_p       = np.minimum(open_p, prices) * (1 - np.abs(np.random.normal(0, sigma * 0.5, n_days)))
    high_p      = np.maximum(high_p, np.maximum(open_p, prices))
    low_p       = np.minimum(low_p,  np.minimum(open_p, prices))

    base_vol    = {"large": 5_000_000, "mid": 1_000_000, "small": 200_000}[mktcap_classes[i]]
    vol_mult    = np.exp(np.random.normal(0, 0.4, n_days))
    ret_amp     = 1 + 3 * np.abs(combined)
    volume      = (base_vol * vol_mult * ret_amp).astype(np.int64)

    vwap_p      = (open_p + prices) / 2
    amount      = volume * vwap_p
    adjfactor   = 1 + np.arange(n_days) * 0.00005

    df = pd.DataFrame({
        "date":      trade_days,              # datetime64[ns] → DDB DATE
        "symbol":    symbols[i],
        "open":      open_p,
        "high":      high_p,
        "low":       low_p,
        "close":     prices,
        "volume":    volume,
        "amount":    amount,
        "vwap":      vwap_p,
        "adjfactor": adjfactor,
    })
    all_rows.append(df)

daily_quote_df = pd.concat(all_rows, ignore_index=True)
print(f"  行情数据生成完成，共 {len(daily_quote_df)} 行")


# ──────────────────────────────────────────────────────────────────────────────
# Step 4: 市值数据
# ──────────────────────────────────────────────────────────────────────────────
print("\n[4/8] 生成市值数据...")
shares_map = dict(zip(symbols, shares))
daily_quote_df["total_mv"] = (
    daily_quote_df["close"] * daily_quote_df["symbol"].map(shares_map)
)
daily_quote_df["float_mv"]     = daily_quote_df["total_mv"] * 0.65
daily_quote_df["shares_total"] = daily_quote_df["symbol"].map(shares_map).astype(np.int64)

mktcap_df = daily_quote_df[["date", "symbol", "total_mv", "float_mv", "shares_total"]].copy()
mktcap_df["symbol"] = mktcap_df["symbol"].astype("category")  # → DDB SYMBOL
print(f"  市值数据生成完成，共 {len(mktcap_df)} 行")

# 清理 daily_quote，去掉市值列；最后转 SYMBOL 类型
daily_quote_df = daily_quote_df[["date", "symbol", "open", "high", "low", "close",
                                  "volume", "amount", "vwap", "adjfactor"]].copy()
daily_quote_df["symbol"] = daily_quote_df["symbol"].astype("category")  # → DDB SYMBOL


# ──────────────────────────────────────────────────────────────────────────────
# Step 5: 行业分类
# ──────────────────────────────────────────────────────────────────────────────
print("\n[5/8] 生成行业分类...")
sw1_map = dict(zip(symbols, [SW1_LIST[i % n_ind] for i in range(N_STOCKS)]))
ds_dates  = daily_quote_df[["date", "symbol"]].drop_duplicates()
ds_dates["sw1"]   = ds_dates["symbol"].map(sw1_map)
ds_dates["sw2"]   = ds_dates["sw1"]
ds_dates["wind1"] = ds_dates["sw1"]
ds_dates["zx1"]   = ds_dates["sw1"]
industry_df = ds_dates[["date", "symbol", "sw1", "sw2", "wind1", "zx1"]].copy()
for col in ["symbol", "sw1", "sw2", "wind1", "zx1"]:
    industry_df[col] = industry_df[col].astype("category")  # → DDB SYMBOL
print(f"  行业数据生成完成，共 {len(industry_df)} 行")


# ──────────────────────────────────────────────────────────────────────────────
# Step 6: 证券池（季末市值排名）
# ──────────────────────────────────────────────────────────────────────────────
print("\n[6/8] 生成证券池...")

def gen_universe(mktcap_df, univ_name, top_n):
    mktcap_pd = mktcap_df.copy()
    mktcap_pd["date"] = pd.to_datetime(mktcap_pd["date"])
    # 找季末交易日
    rebal_dates = (mktcap_pd[mktcap_pd["date"].dt.month.isin([3, 6, 9, 12])]
                   .groupby([mktcap_pd["date"].dt.year,
                              mktcap_pd["date"].dt.month])["date"]
                   .max().values)
    parts = []
    for rd in rebal_dates:
        day_mv = mktcap_pd[mktcap_pd["date"] == rd].nlargest(top_n, "total_mv")
        if len(day_mv) == 0:
            continue
        total_cap = day_mv["total_mv"].sum()
        part = pd.DataFrame({
            "date":      rd.date() if hasattr(rd, "date") else rd,
            "symbol":    day_mv["symbol"].values,
            "weight":    day_mv["total_mv"].values / total_cap,
            "univ_name": univ_name,
        })
        parts.append(part)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()

univ300_df = gen_universe(mktcap_df, "MOCK300", 300)
univ500_df = gen_universe(mktcap_df, "MOCK500", 500)
universe_df = pd.concat([univ300_df, univ500_df], ignore_index=True)
universe_df["symbol"]    = universe_df["symbol"].astype("category")    # → DDB SYMBOL
universe_df["univ_name"] = universe_df["univ_name"].astype("category") # → DDB SYMBOL
print(f"  证券池生成完成，共 {len(universe_df)} 行")


# ──────────────────────────────────────────────────────────────────────────────
# Step 7: 指数行情（等权平均）
# ──────────────────────────────────────────────────────────────────────────────
print("\n[7/8] 生成指数行情...")
mock300_syms = set(univ300_df["symbol"].unique())
mock500_syms = set(univ500_df["symbol"].unique())

dq = daily_quote_df.copy()
dq["date"] = pd.to_datetime(dq["date"])

idx300 = (dq[dq["symbol"].isin(mock300_syms)]
          .groupby("date")[["open", "close", "volume", "amount"]]
          .mean().reset_index())
idx300["symbol"] = "mock300.IDX"
idx300["volume"] = idx300["volume"].astype(np.int64)

idx500 = (dq[dq["symbol"].isin(mock500_syms)]
          .groupby("date")[["open", "close", "volume", "amount"]]
          .mean().reset_index())
idx500["symbol"] = "mock500.IDX"
idx500["volume"] = idx500["volume"].astype(np.int64)

index_quote_df = pd.concat([idx300, idx500], ignore_index=True)
# date 保持 datetime64（groupby date 列已是 datetime64）
index_quote_df["symbol"] = index_quote_df["symbol"].astype("category")  # → DDB SYMBOL
print(f"  指数行情生成完成，共 {len(index_quote_df)} 行")


# ──────────────────────────────────────────────────────────────────────────────
# Step 8: 风险因子（size + momentum）
# ──────────────────────────────────────────────────────────────────────────────
print("\n[8/8] 生成风险因子...")
# size 因子（截面标准化 log 市值）
size_f = (mktcap_df.copy()
          .assign(log_mv=lambda x: np.log(x["total_mv"]))
          .groupby("date")
          .apply(lambda g: g.assign(
              factor_value=(g["log_mv"] - g["log_mv"].mean()) / (g["log_mv"].std() + 1e-10)
          ))
          .reset_index(drop=True)
          [["date", "symbol", "factor_value"]]
          .assign(factor_name="size"))

# momentum 因子（20日收益率截面标准化）
dq_sorted = daily_quote_df.sort_values(["symbol", "date"]).copy()
dq_sorted["date"] = pd.to_datetime(dq_sorted["date"])
dq_sorted["mom20"] = dq_sorted.groupby("symbol")["close"].pct_change(20)
mom_f = (dq_sorted.dropna(subset=["mom20"])
         .groupby("date")
         .apply(lambda g: g.assign(
             factor_value=(g["mom20"] - g["mom20"].mean()) / (g["mom20"].std() + 1e-10)
         ))
         .reset_index(drop=True)
         [["date", "symbol", "factor_value"]]
         .assign(factor_name="momentum"))
mom_f["date"] = mom_f["date"].dt.date

risk_factors_df = pd.concat([size_f, mom_f], ignore_index=True)
risk_factors_df["symbol"]      = risk_factors_df["symbol"].astype("category")      # → DDB SYMBOL
risk_factors_df["factor_name"] = risk_factors_df["factor_name"].astype("category") # → DDB SYMBOL
print(f"  风险因子生成完成，共 {len(risk_factors_df)} 行")


# ──────────────────────────────────────────────────────────────────────────────
# 写入 DolphinDB DFS
# ──────────────────────────────────────────────────────────────────────────────
print("\n写入数据到 DFS...")

def ddb_append(df, db_path, table_name, label=None):
    """Upload a DataFrame to a DolphinDB DFS table.
    category dtype → str 避免 SDK ConversionError；服务端做 SYMBOL 转换。
    """
    # category → str（DolphinDB SDK 不支持 category dtype）
    df2 = df.copy()
    for col in df2.select_dtypes(include="category").columns:
        df2[col] = df2[col].astype(str)
    s.upload({"tmp_upload": df2})
    # 服务端把 STRING 列按目标表 schema 自动转换为 SYMBOL
    s.run(f"loadTable('{db_path}', '{table_name}').append!(tmp_upload)")
    s.run("undef('tmp_upload', VAR)")  # free server memory
    print(f"  ✓ {label or table_name}: {len(df)} 行")

ddb_append(trade_cal_df,   "dfs://base",      "trade_cal")
ddb_append(stock_info_df,  "dfs://base_info",  "stock_info")
ddb_append(daily_quote_df, "dfs://market",     "daily_quote")
ddb_append(index_quote_df[["date","symbol","open","close","volume","amount"]],
           "dfs://market", "index_quote")
ddb_append(mktcap_df,      "dfs://base",       "mktcap")
ddb_append(industry_df,    "dfs://base",       "industry")
ddb_append(universe_df,    "dfs://universe",   "universe_data")
ddb_append(risk_factors_df[["date","symbol","factor_name","factor_value"]],
           "dfs://base",   "risk_factors")

elapsed = time.time() - t0
print(f"\n{'=' * 60}")
print(f"模拟数据生成完成！总耗时: {elapsed:.1f}s")
print(f"  行情数据: {len(daily_quote_df)} 行")
print(f"  指数数据: {len(index_quote_df)} 行")
print(f"  风险因子: {len(risk_factors_df)} 行")
print(f"{'=' * 60}")
