# DailyBullishOversoldMacdAtrCN 研发笔记

> 定位：仅限 A 股日线级别使用。在多头趋势通道内捕捉 ATR 归一化深度负动量超跌买点，同时屏蔽 S1~S5 主力出货信号后 30 个交易日冷却期（支持波段顶峰放量反包提前解除）内的回踩，避免“高位派发后在均线附近接飞刀”。体系完整参考见 [S1–S5 文档](../distribution_s1_s5_reference.md)。

## 待优化目标
- [ ] **止损止盈与回测胜率/盈亏比评估**：对 ATR 止损（或跌破 `long_short_line` 止损）+ 分批止盈规则做历史回测，对比加入双线斜率前后的信号数量、胜率、最大回撤与盈亏比
- [ ] **右侧止跌/转强触发确认**：当前满足条件即连续多日触发信号，可探索“长下影 / 缩量止跌 / 阳包阴 / J 值拐头”等次日或当日入场确认，减少下跌中继提前抄底
- [ ] **大盘系统性风险过滤**：在沪深300 / 中证全指处于明显空头通道或系统性下杀期，进一步收缩信号仓位或提高过滤门槛
- [x] **双线斜率过滤与趋势老化度评估**：已按方案 B 落地 `DualLineTrend` 指标（默认 `slope_window=5`, `atr_period=14`, `min_long_slope_atr=0.01`, `min_short_slope_atr=-0.15`, `min_spread_atr=0.2`, `max_bull_days=90`, `max_bull_gain_pct=0.80`）；在 `Library -> Indicators` 将 `min_short_slope_atr` 调为 `0.0` 即可切换为严格方案 A
- [x] **机构版波动率归一化 MACD（MACDATR）**：用 `MACD 柱 < -k × 前 N 日 ATR`（默认 `N=14, k=0.5`）替代纯历史 MACD 极值比较，消除高/低股价与高低波动率标的的尺度失真
- [x] **A 股主力出货冷却期屏蔽（Distribution）**：集成 S1~S5 五类出货形态与 30 日冷却期过滤（含波段顶峰最高价放量反包提前解除），并完成 **16 个历史经典案例 + 3 个实盘对照案例**的离线回归固化（[distribution_s1_s5_reference.md](../distribution_s1_s5_reference.md)）

## 讨论结论与设计权衡

### 1. 为什么在 `DailyBullishOversoldMacdAtrBuy` 中“双线向上”不能对两条线一刀切？
- **`long_short_line`（`(MA14+MA28+MA57+MA114)/4`）斜率向上**：代表中长期趋势底座仍在抬升，**几乎百利无一害**，适合作为硬过滤门槛。建议用 N 日归一化斜率 `(line[t] - line[t-N]) / (N * ATR14)`，避免股价绝对值与 MA14 扣抵单日噪声干扰。
- **`short_trend_line`（双重 `EMA10`）斜率向上需要权衡**：策略要求 `J < 20` 且 `MACD 柱 < -0.5 × ATR`，本身说明股价已连续调整。急跌型洗盘（连跌 2~3 天）时短期趋势线仍向上，**双线齐头向上确实爆发力最强**；但温水缩量回踩多空线（6~8 天）时，双重 `EMA10` 很容易走平或微弯。若硬卡 `short_trend_line[t] > short_trend_line[t-1]`，可能会误杀温和回踩型买点。
- **建议验证方式**：先在指标层输出 `long_short_slope_atr`、`short_trend_slope_atr`、`dual_line_spread_atr`、`bull_zone_days` 与 `bull_run_gain`，拿实盘样本对比“严格双线齐头向上”与“多空线向上 + 短线不深拐 + 未过度老化”两种口径，再决定是否做成硬过滤或 A/B 分级。

### 2. 与 `Distribution` 主力出货指标的互补关系
- **`Distribution`（S1~S5）防的是“高位放量暴力派发”**（单日天量大阴、次高点巨阴、新高阶梯放量下跌、双头双放量巨阴、顶部绿长红短）。
- **双线斜率 + 趋势老化防的是“无量阴跌 / 高位钝化 / 趋势自然衰竭”**：这类见顶不放巨量、慢慢走平拐头死叉，放量出货指标不会报警，必须靠均线斜率和通道收敛度兜底。

### 3. 当前策略的已知局限性
- **无大盘环境过滤**：大盘单边崩盘时，个股即使短期仍保持多头通道，回踩接飞刀失败概率仍明显上升。
- **同日无止跌动作确认**：目前只看超卖与负动量位置，没有限制 K 线收止跌形态，可能在连续阴跌左侧提前出信号。
- **历史回测统计尚缺**：目前停留在实盘案例核验阶段，尚未生成统计层面的夏普、胜率与盈亏比分布。

## 实盘案例与验证记录

### Distribution（S1~S5）16 个历史案例 + 3 个实盘对照离线回归（19/19 通过）
> 完整表格、原稿定义对照、冷却期反包机制与可重复回归测试说明已汇总至 [distribution_s1_s5_reference.md](../distribution_s1_s5_reference.md) 与 [test_distribution_historical_cases.py](../../tests/indicators/test_distribution_historical_cases.py)。
