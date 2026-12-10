# DailyBullishOversoldMacdAtr 研发笔记

> 跨市场通用版（美股 / 港股 / 日股 / 韩股 / A 股通用），以机构级 ATR 归一化 MACD 替代纯数值回溯 MACD 极值过滤。

## 待优化目标
- [ ] **跨市场成交量派发适配研究**：美股/港股受做空机制与盘前盘后大宗撮合影响，量价派发形态与 A 股不同，需单独调研是否需要适配跨市场量价风控指标
- [ ] **多市场回测分布对比**：对比美股与港股在 `k=0.5` 默认阈值下的触发频率与反弹收益特征
- [x] **双线斜率与趋势老化度过滤**：已按方案 B 集成 `DualLineTrend` 指标（`slope_window=5`, `atr_period=14`, `min_long_slope_atr=0.01`, `min_short_slope_atr=-0.15`, `min_spread_atr=0.2`, `max_bull_days=90`, `max_bull_gain_pct=0.80`），在 `Library -> Indicators` 将 `min_short_slope_atr` 调为 `0.0` 可切回严格方案 A

## 讨论结论与设计权衡
- **为什么用 `MACDATR` 而非 `MACDDepth`**：`MACD / ATR` 把动量拉回波动率尺度下衡量，在 5 元与 200 元标的、以及不同市场（美股高波科技股 vs A 股蓝筹）间更有可比性，同时避免过去 10 天恰好有一根异常脉冲尖峰导致 `max(|MACD|)` 失真的问题。
- **与 `DailyBullishOversoldMacdAtrCN` 的分工**：本策略刻意不绑定仅适用于 A 股 T+1/涨跌停特征的 `Distribution` 出货指标，保留跨市场通用性。
