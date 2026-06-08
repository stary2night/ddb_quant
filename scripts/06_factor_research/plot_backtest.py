"""
DDB-Quant: 回测结果可视化
依赖: dolphindb, pandas, matplotlib, seaborn

用法:
    python scripts/06_factor_research/plot_backtest.py
"""

import dolphindb as ddb
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import seaborn as sns
from pathlib import Path

# ── 中文字体（从 Windows 字体目录加载，WSL 环境适用）────────────────────────
from matplotlib import font_manager
_font_candidates = [
    "/mnt/c/Windows/Fonts/simhei.ttf",
    "/mnt/c/Windows/Fonts/msyh.ttc",
    "/mnt/c/Windows/Fonts/simsun.ttc",
]
for _f in _font_candidates:
    if Path(_f).exists():
        font_manager.fontManager.addfont(_f)
        _fname = font_manager.FontProperties(fname=_f).get_name()
        plt.rcParams["font.sans-serif"] = [_fname] + plt.rcParams["font.sans-serif"]
        break
plt.rcParams["axes.unicode_minus"] = False

# ── 连接 DolphinDB，运行回测 ──────────────────────────────────────────────────
ROOT = Path(__file__).parent.parent.parent
SCRIPTS = ROOT / "scripts"

s = ddb.session()
s.connect("localhost", 8848, "admin", "123456")

print("加载框架...")
s.run(open(SCRIPTS / "load_all.dos", encoding="utf-8").read())

print("运行价值因子回测...")
s.run(open(SCRIPTS / "06_factor_research/value_factor.dos", encoding="utf-8").read())

# ── 从 DolphinDB 取回数据 ─────────────────────────────────────────────────────
daily = s.run("result['daily_returns']")           # date, portfolio_return, benchmark_return, excess_return
stats = s.run("result['stats']")                   # dict
ic    = s.run("result['ic_stats']")                # dict
q_sum = s.run("result['quantile']['summary']")     # group_id, ann_return, ann_vol, win_rate
q_day = s.run("result['quantile']['daily']")       # date, group_id, avg_return

daily["date"] = pd.to_datetime(daily["date"])
daily = daily.sort_values("date").reset_index(drop=True)

# 净值曲线
daily["nav_port"]  = (1 + daily["portfolio_return"]).cumprod()
daily["nav_bench"] = (1 + daily["benchmark_return"]).cumprod()
daily["nav_excess"] = (1 + daily["excess_return"]).cumprod()

# 回撤序列
daily["dd_port"]  = daily["nav_port"]  / daily["nav_port"].cummax()  - 1
daily["dd_bench"] = daily["nav_bench"] / daily["nav_bench"].cummax() - 1

# 月度收益
daily["yr"] = daily["date"].dt.year
daily["mo"] = daily["date"].dt.month
monthly = (
    daily.groupby(["yr", "mo"])
    .agg(port_ret=("portfolio_return",  lambda x: (1 + x).prod() - 1),
         bench_ret=("benchmark_return", lambda x: (1 + x).prod() - 1),
         exc_ret=("excess_return",      lambda x: (1 + x).prod() - 1))
    .reset_index()
)

# 月度超额热力图数据
heatmap_data = monthly.pivot(index="yr", columns="mo", values="exc_ret") * 100
heatmap_data.columns = [f"{m}月" for m in heatmap_data.columns]

# ── 绘图 ──────────────────────────────────────────────────────────────────────
fig = plt.figure(figsize=(18, 22))
fig.suptitle("价值因子回测报告（EP+BP | CSI800 | 2020-2024）",
             fontsize=16, fontweight="bold", y=0.98)

gs = fig.add_gridspec(4, 2, hspace=0.45, wspace=0.35,
                      height_ratios=[2, 1.2, 1.5, 1.5])

# ── 图1：净值曲线 ─────────────────────────────────────────────────────────────
ax1 = fig.add_subplot(gs[0, :])
ax1.plot(daily["date"], daily["nav_port"],   label="策略净值",   color="#E74C3C", linewidth=1.5)
ax1.plot(daily["date"], daily["nav_bench"],  label="沪深300",    color="#3498DB", linewidth=1.5, linestyle="--")
ax1.plot(daily["date"], daily["nav_excess"], label="超额净值",   color="#2ECC71", linewidth=1.2, alpha=0.85)
ax1.axhline(1.0, color="gray", linewidth=0.8, linestyle=":")
ax1.fill_between(daily["date"], daily["dd_port"], 0,
                 alpha=0.12, color="#E74C3C", label="策略回撤")
ax1.set_title("净值曲线与回撤", fontsize=13)
ax1.set_ylabel("净值")
ax1.legend(loc="upper left", fontsize=9)
ax1.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.2f"))
ax1.grid(axis="y", alpha=0.3)

# 标注关键指标
ann_ret = stats["年化收益率"] * 100
ann_exc = stats["年化超额收益"] * 100
sharpe  = stats["夏普比率"]
max_dd  = stats["最大回撤"] * 100
info  = (f"年化收益: {ann_ret:.1f}%  |  年化超额: {ann_exc:.1f}%  |  "
         f"夏普: {sharpe:.2f}  |  最大回撤: {max_dd:.1f}%")
ax1.set_xlabel(info, fontsize=9, color="dimgray")

# ── 图2：月度超额收益热力图 ────────────────────────────────────────────────────
ax2 = fig.add_subplot(gs[1, :])
mask = heatmap_data.isna()
sns.heatmap(heatmap_data, ax=ax2, annot=True, fmt=".1f", center=0,
            cmap="RdYlGn", linewidths=0.5, linecolor="white",
            annot_kws={"size": 8}, mask=mask,
            cbar_kws={"label": "超额收益(%)", "shrink": 0.8})
ax2.set_title("月度超额收益热力图（%）", fontsize=13)
ax2.set_xlabel("")
ax2.set_ylabel("年份")
ax2.tick_params(axis="x", rotation=0)

# ── 图3：月度策略收益柱状图 ───────────────────────────────────────────────────
ax3 = fig.add_subplot(gs[2, :])
colors = ["#E74C3C" if r >= 0 else "#3498DB" for r in monthly["port_ret"]]
x = range(len(monthly))
ax3.bar(x, monthly["port_ret"] * 100, color=colors, alpha=0.75, width=0.6)
ax3.plot(x, monthly["bench_ret"] * 100,
         color="gray", linewidth=1.2, linestyle="--", label="基准月收益")
ax3.axhline(0, color="black", linewidth=0.8)
ax3.set_title("月度收益率（策略 vs 基准）", fontsize=13)
ax3.set_ylabel("月收益率(%)")
ax3.set_xticks(list(x))
ax3.set_xticklabels(
    [f"{r.yr}-{r.mo:02d}" for r in monthly.itertuples()],
    rotation=90, fontsize=7
)
ax3.legend(fontsize=9)
ax3.grid(axis="y", alpha=0.3)

# ── 图4：分层年化收益柱状图 ────────────────────────────────────────────────────
ax4 = fig.add_subplot(gs[3, 0])
q_sum_pd = q_day.groupby("group_id")["avg_return"].mean() * 252 * 100
labels = [f"Q{i}" for i in q_sum_pd.index]
bar_colors = sns.color_palette("RdYlGn", len(q_sum_pd))
ax4.bar(labels, q_sum_pd.values, color=bar_colors, edgecolor="white", alpha=0.85)
ax4.axhline(0, color="black", linewidth=0.8)
ax4.set_title("分层年化收益（Q1=低价值，Q5=高价值）", fontsize=11)
ax4.set_ylabel("年化收益(%)")
ax4.grid(axis="y", alpha=0.3)
for i, v in enumerate(q_sum_pd.values):
    ax4.text(i, v + 0.3 * np.sign(v), f"{v:.1f}%", ha="center", fontsize=9)

# ── 图5：IC 时序柱状图 ────────────────────────────────────────────────────────
ax5 = fig.add_subplot(gs[3, 1])
ic_mean = ic["IC均值(1d)"]
ic_ir   = ic["ICIR(1d)"]
ic_wr   = ic["IC胜率(1d)"] * 100
ic_5d   = ic["IC均值(5d)"]
ic_20d  = ic["IC均值(20d)"]

periods = ["IC(1d)", "IC(5d)", "IC(20d)"]
values  = [ic_mean, ic_5d, ic_20d]
bar_c   = ["#2ECC71" if v >= 0 else "#E74C3C" for v in values]
ax5.bar(periods, values, color=bar_c, alpha=0.8, edgecolor="white")
ax5.axhline(0, color="black", linewidth=0.8)
ax5.set_title("IC 均值（不同预测周期）", fontsize=11)
ax5.set_ylabel("IC 均值")
ax5.grid(axis="y", alpha=0.3)
for i, v in enumerate(values):
    ax5.text(i, v + 0.001 * np.sign(v), f"{v:.4f}", ha="center", fontsize=9)
ax5.set_xlabel(f"ICIR(1d)={ic_ir:.3f}  |  IC胜率={ic_wr:.1f}%", fontsize=9, color="dimgray")

# ── 保存 ──────────────────────────────────────────────────────────────────────
out_path = ROOT / "scripts/06_factor_research/value_factor_report.png"
fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor="white")
print(f"\n图表已保存: {out_path}")
plt.show()
