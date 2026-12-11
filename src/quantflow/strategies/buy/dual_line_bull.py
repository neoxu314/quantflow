"""日K-多头中部区间买入策略。"""

import math
from typing import List

import pandas as pd

from quantflow.indicators.base import IndicatorBase
from quantflow.indicators.factory import IndicatorFactory
from quantflow.strategies.base import BuyStrategy, Condition


def _fmt(val: object, digits: int = 2) -> str:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return "-"
    return f"{num:.{digits}f}" if math.isfinite(num) else "-"


class DailyBullishMidRangeBuy(BuyStrategy):
    """在日线多头区间筛选回调候选。

    短期趋势线需高于多空线，收盘价须位于两线之间，等于任一边界
    也算命中。只要条件持续满足，每根日线都可触发。
    """

    @property
    def name(self) -> str:
        return "DailyBullishMidRange"

    def get_conditions(self) -> List[Condition]:
        # The range check is implemented in generate_signals().
        return []

    def get_required_indicators(self) -> List[IndicatorBase]:
        return [IndicatorFactory.create("DualLine")]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        # 确保计算过双线指标
        if "short_trend_line" not in df.columns:
            ind = IndicatorFactory.create("DualLine")
            df = ind.calculate(df)

        df = df.copy()

        # 条件1：短期趋势线 > 多空线 (多头排列)
        bull_trend = df["short_trend_line"] > df["long_short_line"]

        # 条件2：收盘价在两条线之间 (包含等于)
        # 多头排列下：low_line = long_short_line, high_line = short_trend_line
        price_in_channel = (df["close"] >= df["long_short_line"]) & (
            df["close"] <= df["short_trend_line"]
        )

        df["bullish_mid_range_buy"] = bull_trend & price_in_channel
        df["buy_signal"] = df["bullish_mid_range_buy"]

        df["signal_reason"] = df.apply(
            lambda row: (
                "Price is within bullish channel"
                if row["bullish_mid_range_buy"]
                else ""
            ),
            axis=1,
        )

        return df

    def get_diagnostic_steps(self, df: pd.DataFrame) -> List[dict]:
        if df.empty:
            return []
        if "short_trend_line" not in df.columns or "long_short_line" not in df.columns:
            df = IndicatorFactory.create("DualLine").calculate(df)
        row = df.iloc[-1]
        short_val = row.get("short_trend_line")
        long_val = row.get("long_short_line")
        close_val = row.get("close")
        bull = bool(pd.notna(short_val) and pd.notna(long_val) and short_val > long_val)
        above_long = bool(pd.notna(close_val) and pd.notna(long_val) and close_val >= long_val)
        below_short = bool(pd.notna(close_val) and pd.notna(short_val) and close_val <= short_val)
        return [
            {
                "id": "bull_trend",
                "label": "DualLine 多头排列 (short > long)",
                "passed": bull,
                "detail": f"short={_fmt(short_val)}, long={_fmt(long_val)}",
            },
            {
                "id": "above_long",
                "label": "收盘价 ≥ 多空线",
                "passed": above_long,
                "detail": f"close={_fmt(close_val)}, long={_fmt(long_val)}",
            },
            {
                "id": "below_short",
                "label": "收盘价 ≤ 短期趋势线",
                "passed": below_short,
                "detail": f"close={_fmt(close_val)}, short={_fmt(short_val)}",
            },
        ]
