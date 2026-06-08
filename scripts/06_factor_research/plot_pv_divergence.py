"""
DDB-Quant: 量价背离因子回测可视化
"""

import dolphindb as ddb
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import seaborn as sns
from pathlib import Path
from matplotlib import font_manager

ROOT    = Path(__file__).parent.parent.parent
SCRIPTS = ROOT / "scripts"

# ── 中文字体 ──────────────────────────────────────────────────────────────────
for _f in ["/mnt/c/Windows/Fonts/simhei.ttf", "/mnt/c/Windows/Fonts/msyh.ttc"]:
    if Path(_f).exists():
        font_manager.fontManager.addfont(_f)
        plt.rcParams["font.sans-serif"] = [font_manager.FontProperties(fname=_f).get_name()] + plt.rcParams["font.sans-serif"]
        break
plt.rcParams["axes.unicode_minus"] = False

# ── 连接 & 运行回测 ───────────────────────────────────────────────────────────
s = ddb.session()
s.connect("localhost", 8848, "admin", "123456")

print("加载框架...")
s.run(open(SCRIPTS / "load_all.dos", encoding="utf-8").read())

print("运行量价背离因子回测...")
s.run(open(SCRIPTS / "06_factor_research/pv_divergence_factor.dos", encoding="utf-8").read())

# ── 取回数据 ──────────────────────────────────────────────────────────────────
daily = s.run("result['daily_returns']")
stats = s.run("result['stats']")
ic    = s.run("result['ic_stats']")
q_sum = s.run("result['quantile']['summary']")
q_day = s.run("result['quantile']['daily']")

daily["date"] = pd.to_datetime(daily["date"])
daily = daily.sort_values("date").reset_index(drop=True)
daily["nav_port"] = (1 + daily["portfolio_return"]).cumprod()
daily["dd_port"]  = daily["nav_port"] / daily["nav_port"].cummax() - 1

daily["yr"] = daily["date"].dt.year
daily["mo"] = daily["date"].dt.month
monthly = (
    daily.groupby(["yr", "mo"])
    .agg(port_ret=("portfolio_return", lambda x: (1 + x).prod() - 1))
    .reset_index()
)
heatmap_data = monthly.pivot(index="yr", columns="mo", values="port_ret") * 100
heatmap_data.columns = [f"{m}月" for m in heatmap_data.columns]

# ── 绘图 ──────────────────────────────────────────────────────────────────────
fig = plt.figure(figsize=(18, 22))
fig.suptitle("量价背离因子回测报告（PV-Divergence | CSI800 | 2020-2024）",
             fontsize=16, fontweight="bold", y=0.98)
gs = fig.add_gridspec(4, 2, hspace=0.45, wspace=0.35, height_ratios=[2, 1.2, 1.5, 1.5])

# 图1：净值曲线（多空策略，无基准）
ax1 = fig.add_subplot(gs[0, :])
ax1.plot(daily["date"], daily["nav_port"], label="多空组合净值", color="#E74C3C", linewidth=1.5)
ax1.axhline(1.0, color="gray", linewidth=0.8, linestyle=":")
ax1.fill_between(daily["date"], daily["dd_port"], 0, alpha=0.12, color="#E74C3C", label="回撤")
ax1.set_title("多空组合净值曲线（benchmark = 0）", fontsize=13)
ax1.set_ylabel("净值")
ax1.legend(loc="upper left", fontsize=9)
ax1.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.2f"))
ax1.grid(axis="y", alpha=0.3)
info = (f"年化收益: {stats['年化收益率']*100:.1f}%  |  "
        f"夏普: {stats['夏普比率']:.2f}  |  最大回撤: {stats['最大回撤']*100:.1f}%")
ax1.set_xlabel(info, fontsize=9, color="dimgray")

# 图2：月度收益热力图
ax2 = fig.add_subplot(gs[1, :])
sns.heatmap(heatmap_data, ax=ax2, annot=True, fmt=".1f", center=0,
            cmap="RdYlGn", linewidths=0.5, linecolor="white",
            annot_kws={"size": 8}, mask=heatmap_data.isna(),
            cbar_kws={"label": "月收益(%)", "shrink": 0.8})
ax2.set_title("月度收益热力图（%，多空绝对收益）", fontsize=13)
ax2.set_xlabel("")
ax2.set_ylabel("年份")
ax2.tick_params(axis="x", rotation=0)

# 图3：月度收益柱状图
ax3 = fig.add_subplot(gs[2, :])
colors = ["#E74C3C" if r >= 0 else "#3498DB" for r in monthly["port_ret"]]
x = range(len(monthly))
ax3.bar(x, monthly["port_ret"] * 100, color=colors, alpha=0.75, width=0.6)
ax3.axhline(0, color="black", linewidth=0.8)
ax3.set_title("月度收益率（多空绝对收益）", fontsize=13)
ax3.set_ylabel("月收益率(%)")
ax3.set_xticks(list(x))
ax3.set_xticklabels([f"{r.yr}-{r.mo:02d}" for r in monthly.itertuples()], rotation=90, fontsize=7)
ax3.legend(fontsize=9)
ax3.grid(axis="y", alpha=0.3)

# 图4：分层收益
ax4 = fig.add_subplot(gs[3, 0])
q_ann = q_day.groupby("group_id")["avg_return"].mean() * 252 * 100
labels = [f"Q{i}" for i in q_ann.index]
ax4.bar(labels, q_ann.values, color=sns.color_palette("RdYlGn", len(q_ann)), edgecolor="white", alpha=0.85)
ax4.axhline(0, color="black", linewidth=0.8)
ax4.set_title("分层年化收益（Q1=低背离，Q5=高背离）", fontsize=11)
ax4.set_ylabel("年化收益(%)")
ax4.grid(axis="y", alpha=0.3)
for i, v in enumerate(q_ann.values):
    ax4.text(i, v + 0.3 * np.sign(v), f"{v:.1f}%", ha="center", fontsize=9)

# 图5：IC分析
ax5 = fig.add_subplot(gs[3, 1])
periods = ["IC(1d)", "IC(5d)", "IC(20d)"]
values  = [ic["IC均值(1d)"], ic["IC均值(5d)"], ic["IC均值(20d)"]]
ax5.bar(periods, values, color=["#2ECC71" if v >= 0 else "#E74C3C" for v in values], alpha=0.8, edgecolor="white")
ax5.axhline(0, color="black", linewidth=0.8)
ax5.set_title("IC 均值（不同预测周期）", fontsize=11)
ax5.set_ylabel("IC 均值")
ax5.grid(axis="y", alpha=0.3)
for i, v in enumerate(values):
    ax5.text(i, v + 0.001 * np.sign(v), f"{v:.4f}", ha="center", fontsize=9)
ax5.set_xlabel(f"ICIR(1d)={ic['ICIR(1d)']:.3f}  |  IC胜率={ic['IC胜率(1d)']*100:.1f}%", fontsize=9, color="dimgray")

out_path = ROOT / "scripts/06_factor_research/pv_divergence_report.png"
fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor="white")
print(f"\n图表已保存: {out_path}")
plt.show()
