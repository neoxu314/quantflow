"""日K-多头区间超卖策略。"""

import math
from typing import List

import pandas as pd

from quantflow.indicators.base import IndicatorBase
from quantflow.indicators.factory import IndicatorFactory
from quantflow.strategies.base import BuyStrategy, Condition


def _fmt_num(val: object, digits: int = 2, signed: bool = False) -> str:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return "-"
    if not math.isfinite(num):
        return "-"
    spec = f"+.{digits}f" if signed else f".{digits}f"
    return format(num, spec)


def _base_oversold_steps(row: pd.Series) -> List[dict]:
    short_val = row.get("short_trend_line")
    long_val = row.get("long_short_line")
    close_val = row.get("close")
    j_val = row.get("J")
    bull = bool(pd.notna(short_val) and pd.notna(long_val) and short_val > long_val)
    support = bool(pd.notna(close_val) and pd.notna(long_val) and close_val >= long_val)
    oversold = bool(pd.notna(j_val) and j_val < 20)
    return [
        {
            "id": "bull_trend",
            "label": "DualLine 多头排列 (short > long)",
            "passed": bull,
            "detail": f"short={_fmt_num(short_val)}, long={_fmt_num(long_val)}",
        },
        {
            "id": "support_held",
            "label": "支撑未破 (close ≥ long)",
            "passed": support,
            "detail": f"close={_fmt_num(close_val)}, long={_fmt_num(long_val)}",
        },
        {
            "id": "oversold",
            "label": "KDJ 超卖 (J < 20)",
            "passed": oversold,
            "detail": f"J={_fmt_num(j_val, 1)}",
        },
    ]


def _macd_atr_step(row: pd.Series) -> dict:
    macd_val = row.get("MACD")
    prev_atr = row.get("macd_prev_atr")
    thr = row.get("macd_atr_threshold")
    passed = bool(pd.notna(row.get("is_macd_atr_oversold")) and row.get("is_macd_atr_oversold"))
    ratio = (
        float(macd_val) / float(prev_atr)
        if pd.notna(macd_val) and pd.notna(prev_atr) and float(prev_atr) > 0
        else math.nan
    )
    return {
        "id": "macd_atr_deep",
        "label": "MACDATR 深度负动量 (MACD < -k·ATR)",
        "passed": passed,
        "detail": f"MACD/ATR={_fmt_num(ratio, 3)} (thr={_fmt_num(thr, 4)})",
    }


def _trend_healthy_step(row: pd.Series) -> dict:
    passed = bool(
        pd.notna(row.get("is_dual_line_trend_healthy"))
        and row.get("is_dual_line_trend_healthy")
    )
    ls = _fmt_num(row.get("long_short_slope_atr"), 2, signed=True)
    ss = _fmt_num(row.get("short_trend_slope_atr"), 2, signed=True)
    sp = _fmt_num(row.get("dual_line_spread_atr"), 2)
    aged_raw = row.get("is_trend_aged")
    aged = bool(pd.notna(aged_raw) and aged_raw)
    return {
        "id": "trend_healthy",
        "label": "DualLineTrend 趋势健康",
        "passed": passed,
        "detail": f"LSlope={ls}, SSlope={ss}, Spread={sp}, aged={aged}",
    }


class DailyBullishOversoldBuy(BuyStrategy):
    """在日线多头区间筛选超卖候选。

    同一根日线需满足：短期趋势线高于多空线，KDJ J 小于 20，
    且收盘价不低于多空线。只要条件持续满足，每根日线都可触发。
    入场确认与持有期限由后续研究或回测单独定义。
    """

    @property
    def name(self) -> str:
        return "DailyBullishOversold"

    def get_conditions(self) -> List[Condition]:
        return []

    def get_required_indicators(self) -> List[IndicatorBase]:
        return [IndicatorFactory.create("DualLine"), IndicatorFactory.create("KDJ")]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        # 确保计算过双线指标
        if "short_trend_line" not in df.columns:
            ind = IndicatorFactory.create("DualLine")
            df = ind.calculate(df)
        
        # 确保计算过 KDJ 指标
        if "J" not in df.columns:
            ind = IndicatorFactory.create("KDJ")
            df = ind.calculate(df)

        df = df.copy()

        # 条件1：短期趋势线 > 多空线 (多头排列)
        bull_trend = df["short_trend_line"] > df["long_short_line"]

        # 条件2：KDJ 的 J 值 < 20 (超卖)
        oversold = df["J"] < 20

        # 条件3：收盘价 ≥ 多空线 (未破位)
        support_held = df["close"] >= df["long_short_line"]

        # 综合判定
        df["bullish_oversold_buy"] = bull_trend & oversold & support_held
        df["buy_signal"] = df["bullish_oversold_buy"]

        df["signal_reason"] = df.apply(
            lambda row: (
                f"Oversold J={row['J']:.1f} in bull channel"
                if row["bullish_oversold_buy"]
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
        if "J" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)
        return _base_oversold_steps(df.iloc[-1])


class DailyBullishOversoldMacdBuy(BuyStrategy):
    """在日线多头区间筛选带 MACD 深度负动量过滤的超卖候选。

    在同一根日线上同时满足：短期趋势线高于多空线、KDJ J 小于 20、
    收盘价不低于多空线，且当日 MACD 柱状图严格低于前 N 个交易日
    MACD 柱状图绝对值最大值的 -m 倍（默认 N=10, m=0.5）。
    """

    @property
    def name(self) -> str:
        return "DailyBullishOversoldMacd"

    def get_conditions(self) -> List[Condition]:
        return []

    def get_required_indicators(self) -> List[IndicatorBase]:
        return [
            IndicatorFactory.create("DualLine"),
            IndicatorFactory.create("KDJ"),
            IndicatorFactory.create("MACD"),
            IndicatorFactory.create("MACDDepth"),
        ]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        if "short_trend_line" not in df.columns or "long_short_line" not in df.columns:
            df = IndicatorFactory.create("DualLine").calculate(df)

        if "J" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)

        if "MACD" not in df.columns:
            df = IndicatorFactory.create("MACD").calculate(df)

        if (
            "is_macd_deep_oversold" not in df.columns
            or "macd_depth_threshold" not in df.columns
        ):
            df = IndicatorFactory.create("MACDDepth").calculate(df)

        df = df.copy()

        bull_trend = df["short_trend_line"] > df["long_short_line"]
        oversold = df["J"] < 20
        support_held = df["close"] >= df["long_short_line"]
        macd_deep = df["is_macd_deep_oversold"].fillna(False).astype(bool)

        df["bullish_oversold_macd_buy"] = (
            bull_trend & oversold & support_held & macd_deep
        )
        df["buy_signal"] = df["bullish_oversold_macd_buy"]

        df["signal_reason"] = df.apply(
            lambda row: (
                f"Oversold J={row['J']:.1f}, MACD={row['MACD']:.4f} "
                f"< {row['macd_depth_threshold']:.4f} in bull channel"
                if row["bullish_oversold_macd_buy"]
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
        if "J" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)
        if "MACD" not in df.columns:
            df = IndicatorFactory.create("MACD").calculate(df)
        if (
            "is_macd_deep_oversold" not in df.columns
            or "macd_depth_threshold" not in df.columns
        ):
            df = IndicatorFactory.create("MACDDepth").calculate(df)
        row = df.iloc[-1]
        macd_deep = bool(
            pd.notna(row.get("is_macd_deep_oversold")) and row.get("is_macd_deep_oversold")
        )
        return [
            *_base_oversold_steps(row),
            {
                "id": "macd_deep",
                "label": "MACDDepth 深度负动量",
                "passed": macd_deep,
                "detail": (
                    f"MACD={_fmt_num(row.get('MACD'), 4)}, "
                    f"thr={_fmt_num(row.get('macd_depth_threshold'), 4)}"
                ),
            },
        ]


def _format_slope_suffix(row: pd.Series) -> str:
    """Format optional dual-line ATR slope suffix for triggered signal reasons."""
    l_slope = row.get("long_short_slope_atr")
    s_slope = row.get("short_trend_slope_atr")
    if pd.notna(l_slope) and pd.notna(s_slope):
        return f", LSlope={float(l_slope):+.2f}, SSlope={float(s_slope):+.2f}"
    return ""


class DailyBullishOversoldMacdAtrBuy(BuyStrategy):
    """在日线多头区间筛选带 ATR 归一化 MACD 深度负动量与双线趋势质量过滤的超卖候选。

    在同一根日线上同时满足：短期趋势线高于多空线、KDJ J 小于 20、
    收盘价不低于多空线、当日 MACD 柱状图严格低于前 N 日均真实波幅
    ATR 的 -k 倍（默认 N=14, k=0.5），以及方案 B 双线斜率与趋势老化度检查
    （多空线斜率严格向上，允许短期趋势线洗盘微拐但禁止深跌与濒临死叉，并屏蔽老且透支的鱼尾行情）。
    """

    @property
    def name(self) -> str:
        return "DailyBullishOversoldMacdAtr"

    def get_conditions(self) -> List[Condition]:
        return []

    def get_required_indicators(self) -> List[IndicatorBase]:
        return [
            IndicatorFactory.create("DualLine"),
            IndicatorFactory.create("KDJ"),
            IndicatorFactory.create("MACD"),
            IndicatorFactory.create("MACDATR"),
            IndicatorFactory.create("DualLineTrend"),
        ]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        if "short_trend_line" not in df.columns or "long_short_line" not in df.columns:
            df = IndicatorFactory.create("DualLine").calculate(df)

        if "J" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)

        if "MACD" not in df.columns:
            df = IndicatorFactory.create("MACD").calculate(df)

        if (
            "is_macd_atr_oversold" not in df.columns
            or "macd_atr_threshold" not in df.columns
            or "macd_prev_atr" not in df.columns
        ):
            df = IndicatorFactory.create("MACDATR").calculate(df)

        if "is_dual_line_trend_healthy" not in df.columns:
            df = IndicatorFactory.create("DualLineTrend").calculate(df)

        df = df.copy()

        bull_trend = df["short_trend_line"] > df["long_short_line"]
        oversold = df["J"] < 20
        support_held = df["close"] >= df["long_short_line"]
        macd_atr_deep = df["is_macd_atr_oversold"].fillna(False).astype(bool)
        trend_healthy = df["is_dual_line_trend_healthy"].fillna(False).astype(bool)

        df["bullish_oversold_macd_atr_buy"] = (
            bull_trend & oversold & support_held & macd_atr_deep & trend_healthy
        )
        df["buy_signal"] = df["bullish_oversold_macd_atr_buy"]

        df["signal_reason"] = df.apply(
            lambda row: (
                f"Oversold J={row['J']:.1f}, MACD={row['MACD']:.4f} "
                f"< {row['macd_atr_threshold']:.4f} "
                f"(MACD/ATR={row['MACD'] / row['macd_prev_atr']:.2f}"
                f"{_format_slope_suffix(row)}) in bull channel"
                if row["bullish_oversold_macd_atr_buy"]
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
        if "J" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)
        if "MACD" not in df.columns:
            df = IndicatorFactory.create("MACD").calculate(df)
        if (
            "is_macd_atr_oversold" not in df.columns
            or "macd_atr_threshold" not in df.columns
            or "macd_prev_atr" not in df.columns
        ):
            df = IndicatorFactory.create("MACDATR").calculate(df)
        if "is_dual_line_trend_healthy" not in df.columns:
            df = IndicatorFactory.create("DualLineTrend").calculate(df)
        row = df.iloc[-1]
        return [
            *_base_oversold_steps(row),
            _macd_atr_step(row),
            _trend_healthy_step(row),
        ]


class DailyBullishOversoldMacdAtrCnBuy(BuyStrategy):
    """【仅限A股】日线多头区间 ATR 归一化超卖 + 方案B双线趋势过滤 + 主力出货冷却期屏蔽策略。

    适用于 A 股日线级别。在 DailyBullishOversoldMacdAtrBuy 全部条件
    （双线多头排列、KDJ J < 20、收盘价 >= 多空线、MACD 柱 < -k * 前N日ATR、
    多空线斜率向上且短期线未深拐及未处于老透支鱼尾期）基础上，额外要求最近
    cooldown_days 个交易日（默认 30 日，支持波段顶峰最高价放量反包提前解除）
    内未触发 S1~S5 主力出货信号，避免高位出货后在均线附近接飞刀。
    """

    @property
    def name(self) -> str:
        return "DailyBullishOversoldMacdAtrCN"

    def get_conditions(self) -> List[Condition]:
        return []

    def get_required_indicators(self) -> List[IndicatorBase]:
        return [
            IndicatorFactory.create("DualLine"),
            IndicatorFactory.create("KDJ"),
            IndicatorFactory.create("MACD"),
            IndicatorFactory.create("MACDATR"),
            IndicatorFactory.create("DualLineTrend"),
            IndicatorFactory.create("Distribution"),
        ]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        if "short_trend_line" not in df.columns or "long_short_line" not in df.columns:
            df = IndicatorFactory.create("DualLine").calculate(df)

        if "J" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)

        if "MACD" not in df.columns:
            df = IndicatorFactory.create("MACD").calculate(df)

        if (
            "is_macd_atr_oversold" not in df.columns
            or "macd_atr_threshold" not in df.columns
            or "macd_prev_atr" not in df.columns
        ):
            df = IndicatorFactory.create("MACDATR").calculate(df)

        if "is_dual_line_trend_healthy" not in df.columns:
            df = IndicatorFactory.create("DualLineTrend").calculate(df)

        if "in_distribution_cooldown" not in df.columns:
            df = IndicatorFactory.create("Distribution").calculate(df)

        df = df.copy()

        bull_trend = df["short_trend_line"] > df["long_short_line"]
        oversold = df["J"] < 20
        support_held = df["close"] >= df["long_short_line"]
        macd_atr_deep = df["is_macd_atr_oversold"].fillna(False).astype(bool)
        trend_healthy = df["is_dual_line_trend_healthy"].fillna(False).astype(bool)
        not_in_cooldown = ~df["in_distribution_cooldown"].fillna(False).astype(bool)

        df["bullish_oversold_macd_atr_cn_buy"] = (
            bull_trend
            & oversold
            & support_held
            & macd_atr_deep
            & trend_healthy
            & not_in_cooldown
        )
        df["buy_signal"] = df["bullish_oversold_macd_atr_cn_buy"]

        df["signal_reason"] = df.apply(
            lambda row: (
                f"[A股] Oversold J={row['J']:.1f}, MACD={row['MACD']:.4f} "
                f"< {row['macd_atr_threshold']:.4f} "
                f"(MACD/ATR={row['MACD'] / row['macd_prev_atr']:.2f}"
                f"{_format_slope_suffix(row)}), "
                f"no distribution cooldown"
                if row["bullish_oversold_macd_atr_cn_buy"]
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
        if "J" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)
        if "MACD" not in df.columns:
            df = IndicatorFactory.create("MACD").calculate(df)
        if (
            "is_macd_atr_oversold" not in df.columns
            or "macd_atr_threshold" not in df.columns
            or "macd_prev_atr" not in df.columns
        ):
            df = IndicatorFactory.create("MACDATR").calculate(df)
        if "is_dual_line_trend_healthy" not in df.columns:
            df = IndicatorFactory.create("DualLineTrend").calculate(df)
        if "in_distribution_cooldown" not in df.columns:
            df = IndicatorFactory.create("Distribution").calculate(df)
        row = df.iloc[-1]
        in_cooldown = bool(
            pd.notna(row.get("in_distribution_cooldown"))
            and row.get("in_distribution_cooldown")
        )
        tags = [
            tag
            for col, tag in (
                ("dist_s1", "S1"),
                ("dist_s2", "S2"),
                ("dist_s3", "S3"),
                ("dist_s4", "S4"),
                ("dist_s5", "S5"),
            )
            if pd.notna(row.get(col)) and bool(row.get(col))
        ]
        detail = f"cooldown={in_cooldown}" + (f" ({','.join(tags)})" if tags else "")
        return [
            *_base_oversold_steps(row),
            _macd_atr_step(row),
            _trend_healthy_step(row),
            {
                "id": "not_in_cooldown",
                "label": "Distribution 非出货冷却期",
                "passed": not in_cooldown,
                "detail": detail,
            },
        ]
