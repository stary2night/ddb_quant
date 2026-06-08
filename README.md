# DDB-Quant：基于 DolphinDB 的量化因子研究系统

参照 auto_all 系统的 sim 组件设计，以 DolphinDB 为核心计算引擎实现的量化因子研究框架。

## 项目定位

**适用范围**：组合优化范式的股票因子投资研究
- 时间截面统一调整持仓权重（定期调仓）
- 不涉及订单、撮合等交易执行细节
- 适合大多数股票量化 Alpha 研究场景

**核心设计理念**：
- DolphinDB 的 `CONTEXT BY`（面板计算）完全替代 C++ 的 `FOR_DI { FOR_II { } }` 双重循环
- 声明式 SQL 替代命令式指针操作，逻辑更清晰
- 用户只需实现一个因子函数，其余全部由框架处理

## 与 auto_all 的对应关系

| auto_all 组件 | DDB-Quant 等价实现 |
|---------------|--------------------|
| `AlphaBase::invoke_daily()` | `run_alpha_pipeline()` |
| `AlphaOperationBase` 链 | `apply_alpha_ops(ops)` |
| `StatBase` | `calc_perf_fast()` |
| `PortfolioSimBase::run_sim()` | `run_backtest()` → `run_backtest_fast()` |
| `alpha_is_money=false` + `scale_size_ignore_nan` | `op_scale()` |
| `delay=1` | `move(alpha_value, 1) CONTEXT BY symbol` |
| `interval` 调仓频率 | `get_rebalance_dates()` + `ffill_panel()` |
| `FOR_DI` 时间循环 | DolphinDB `CONTEXT BY date` |
| `AlphaMetaBase` | `build_composite_alpha()` |

## 快速上手

### 前置条件

1. DolphinDB Server 2.0+ 已运行（本地部署）
2. 有写入权限的 admin 账号

### 1. 初始化数据库（只需执行一次）

```dolphindb
run("/mnt/c/Users/dengl/my_projects/auto_all/ddb_quant/scripts/01_setup/create_databases.dos")
```

### 2. 生成模拟测试数据（只需执行一次）

```dolphindb
run("/mnt/c/Users/dengl/my_projects/auto_all/ddb_quant/scripts/00_test_data/generate_mock_data.dos")
```

生成内容：
- 500 只模拟股票（300SZ + 200SH），2019-2023 年约 1200 个交易日
- 使用 GBM（几何布朗运动）加市场因子 + 行业因子模拟价格
- MOCK300 和 MOCK500 证券池（按市值排名季度更新）
- 行业分类、市值、风险因子、交易日历

### 3. 加载所有模块

```dolphindb
run("/mnt/c/Users/dengl/my_projects/auto_all/ddb_quant/scripts/load_all.dos")
```

### 4. 编写并运行因子回测

```dolphindb
// 第一步：定义因子（用户只需写这一个函数）
def my_alpha(data) {
    return select date, symbol,
               close / move(close, 20) - 1.0 as alpha_value
           from data
           context by symbol
}

// 第二步：配置 AlphaOp 处理链
ops = [
    dict(["name","prob"],  ["winsorize", 0.05]),
    dict(["name","bound"], ["zscore", 3.0]),
    dict(["name","col"],   ["neutralize_industry", "sw1"]),
    dict(["name"],         ["scale"])
]

// 第三步：运行回测
result = run_backtest(
    alpha_func   = my_alpha,
    univ_name    = "MOCK300",
    start_date   = 2020.01.01,
    end_date     = 2023.12.31,
    alpha_ops    = ops,
    delay        = 1,
    interval     = 5,
    bench_symbol = "mock300.IDX"
)

// 第四步：查看结果
print(result["stats"])
print(result["ic_stats"])
```

## 项目结构

```
ddb_quant/
├── README.md                          ← 本文件（快速参考）
├── 架构设计.md                         ← 详细架构与学习指南
├── scripts/
│   ├── 00_test_data/
│   │   └── generate_mock_data.dos     ← 模拟数据生成
│   ├── 01_setup/
│   │   └── create_databases.dos       ← DFS 数据库建库（月度分区）
│   ├── 02_core/                       ← 核心引擎模块
│   │   ├── common.dos                 ← 公共工具（ffill_panel、print_sep 等）
│   │   ├── trade_calendar.dos         ← 交易日历
│   │   ├── universe.dos               ← 证券池管理 + 可交易掩码
│   │   ├── alpha_ops.dos              ← AlphaOp 因子操作链（11种操作）
│   │   ├── alpha_base.dos             ← 因子数据加载 + 执行管道
│   │   ├── stat_engine.dos            ← 绩效统计引擎（含 calc_perf_fast）
│   │   ├── alpha_meta.dos             ← 多因子合成
│   │   └── backtest_engine.dos        ← 主回测引擎
│   ├── 03_alpha_library/
│   │   └── alpha_library.dos          ← 内置因子库（13 个因子）
│   ├── 04_tests/
│   │   └── e2e_test.dos               ← 端到端测试（10 个用例，全部通过）
│   ├── load_all.dos                   ← 统一模块加载脚本
│   └── quickstart.dos                 ← 快速上手示例（3个场景）
└── notebooks/
    └── 01_quick_start.ipynb           ← Jupyter 使用示例
```

## 核心 API

### run_backtest() — 主回测函数

```dolphindb
result = run_backtest(
    alpha_func,                      // 因子函数：f(data) -> Table(date,symbol,alpha_value)
    univ_name,                       // 证券池："MOCK300"/"MOCK500" 或 symbol vector
    start_date,                      // 回测起始日期
    end_date,                        // 回测结束日期
    alpha_ops    = [],               // AlphaOp 处理链（见下表）
    delay        = 1,                // 因子延迟（1=T-1日因子决定T日持仓）
    interval     = 1,                // 调仓频率（1=日频, 5=周频, 21=月频）
    bench_symbol = "mock300.IDX",    // 基准指数代码
    alpha_is_money = 0,              // 0=权重归一化; 1=绝对金额
    save_result  = 0                 // 1=持久化到 dfs://results
)
```

返回 dict：

| 键 | 内容 |
|----|------|
| `result["stats"]` | 绩效汇总（年化收益、夏普、IR、最大回撤等12项） |
| `result["ic_stats"]` | IC/ICIR 统计（1d/5d/20d多周期） |
| `result["daily_returns"]` | 每日组合/基准/超额收益 Table |
| `result["weights"]` | 每日持仓权重面板 Table |
| `result["turnover"]` | 每日换手率 Table |
| `result["quantile"]` | 分层回测结果 dict（daily + summary） |

### run_backtest_multi() — 多因子回测

```dolphindb
result = run_backtest_multi(
    alpha_funcs    = [f1, f2, f3],   // 因子函数列表
    univ_name      = "MOCK300",
    start_date     = 2020.01.01,
    end_date       = 2023.12.31,
    per_alpha_ops  = NULL,           // 各因子独立 ops（NULL=不处理）
    combine_method = "equal",        // "equal"/"weighted"/"ic"
    combine_weights = NULL,          // weighted 时的权重向量
    post_ops       = [],             // 合成后统一应用的 ops
    bench_symbol   = "mock300.IDX"
)
```

### run_param_scan() — 参数扫描

```dolphindb
// 单参数
scan = run_param_scan(
    alpha_func_factory,              // f(params_dict) -> alpha_func
    dict(["period"], [[5,10,20,40]]),
    "MOCK300", 2020.01.01, 2023.12.31
)

// 多参数（自动笛卡尔积）
scan = run_param_scan(
    factory,
    dict(["period","bound"], [[10,20], [2.0,3.0]]),  // 2×2=4组
    "MOCK300", 2020.01.01, 2023.12.31
)
```

### AlphaOp 操作列表

| 操作名 | 参数键 | 默认值 | 说明 |
|--------|--------|--------|------|
| `winsorize` | `prob` | 0.05 | 分位数去极值 |
| `winsorize_median` | `n` | 3.0 | MAD 去极值 |
| `zscore` | `bound` | 3.0 | 截面标准化 + 截断 |
| `rank` | — | — | 截面排名，映射到 [-1,1] |
| `scale` | — | — | 权重归一化（\|w\|之和=1） |
| `long_only` | — | — | 清零负值（只保留多头） |
| `neutralize_industry` | `col` | "sw1" | 行业内截面去均值 |
| `neutralize_risk` | `factor` | 必填 | OLS 残差中性化 |
| `decay` | `days` | 5 | 线性衰减加权平均 |
| `ma` | `days` | 5 | 简单移动平均 |
| `slice` | `n_groups`, `pos` | 5, 5 | 分组截取 |

### 内置因子库（alpha_library.dos）

| 类别 | 函数名 | 说明 |
|------|--------|------|
| 动量 | `alpha_momentum(data, n=20)` | N 日收益率 |
| 动量 | `alpha_mom_minus_rev(data)` | 中期动量 - 短期反转 |
| 动量 | `alpha_ma_deviation(data, fast=5, slow=20)` | 均线偏离度 |
| 反转 | `alpha_reversal(data, n=5)` | N 日短期反转 |
| 反转 | `alpha_open_reversal(data)` | 日内反转（收盘-开盘） |
| 量价 | `alpha_price_volume_corr(data, n=20)` | 量价背离（负相关） |
| 量价 | `alpha_vwap_deviation(data)` | VWAP 偏离度 |
| 量价 | `alpha_amount_accel(data)` | 成交额加速度 |
| 波动率 | `alpha_low_volatility(data, n=20)` | 低波动溢价 |
| 波动率 | `alpha_amplitude(data, n=5)` | 振幅因子 |
| 技术 | `alpha_rsi_reversal(data, n=14)` | RSI 超卖反转 |
| 技术 | `alpha_boll_position(data, n=20)` | 布林带位置 |
| 市值 | `alpha_size(data)` | 小市值效应 |

## 数据库结构

| 数据库 | 分区方案 | 表 | 说明 |
|--------|----------|----|------|
| `dfs://market` | MONTH × HASH[SYMBOL,10]，TSDB | `daily_quote` | 日行情（OHLCV+vwap+adjfactor） |
| `dfs://market` | 同上 | `index_quote` | 指数行情（基准用） |
| `dfs://base` | MONTH，TSDB | `trade_cal` | 交易日历 |
| `dfs://base` | MONTH，TSDB | `industry` | 行业分类（sw1/sw2/wind1/zx1） |
| `dfs://base` | MONTH，TSDB | `mktcap` | 市值数据 |
| `dfs://base` | MONTH，TSDB | `risk_factors` | 风险因子（Long格式） |
| `dfs://base_info` | HASH[SYMBOL,10] | `stock_info` | 股票基本信息（list_date等） |
| `dfs://universe` | MONTH，TSDB | `universe_data` | 证券池成分（季度调仓） |
| `dfs://results` | MONTH，TSDB | `bt_returns` | 回测每日收益（可选持久化） |
| `dfs://results` | MONTH，TSDB | `bt_weights` | 回测持仓权重（可选持久化） |

## 运行测试

```dolphindb
run("/mnt/c/Users/dengl/my_projects/auto_all/ddb_quant/scripts/04_tests/e2e_test.dos")
// 预期：10/10 通过
```

## 已知限制

- `run_param_scan` 的多参数列顺序与传入 dict 的 key 顺序可能不一致（DolphinDB dict 无序）
- 不支持高频（分钟级）因子，仅支持日频
- 不支持组合优化类 AlphaOp（Markowitz、opt_trading）
- 不支持实盘对接
