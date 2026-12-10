"""Dual-Line Trend Slope & Aging Filter Indicator (Option B)."""

from __future__ import annotations

import math
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from quantflow.indicators.base import IndicatorBase
from quantflow.indicators.custom.dual_line import DualLineIndicator


def _validate_positive_int(value: Any, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} must be an integer >= 1, got {value!r}")
    return value


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strict_positive: bool = False,
) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    val = float(value)
    if strict_positive and val <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    if min_value is not None and val < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value!r}")
    return val


class DualLineTrendIndicator(IndicatorBase):
    """Evaluate dual-line trend slope, channel spread, and bull-run aging.

    Implements Option B trend-quality filtering for pullback strategies:
    - Enforces a strict upward ATR-normalized slope floor on ``long_short_line``.
    - Permits gentle pullback flattening/dips on ``short_trend_line`` while
      rejecting steep downward dives or near-dead-cross compressed spreads.
    - Blocks only aged AND overextended fish-tail bull runs (both duration and
      cumulative run gain exceed their thresholds).
    """

    def __init__(
        self,
        slope_window: int = 5,
        atr_period: int = 14,
        min_long_slope_atr: float = 0.01,
        min_short_slope_atr: float = -0.15,
        min_spread_atr: float = 0.2,
        max_bull_days: int = 90,
        max_bull_gain_pct: float = 0.80,
    ):
        self.slope_window = slope_window
        self.atr_period = atr_period
        self.min_long_slope_atr = min_long_slope_atr
        self.min_short_slope_atr = min_short_slope_atr
        self.min_spread_atr = min_spread_atr
        self.max_bull_days = max_bull_days
        self.max_bull_gain_pct = max_bull_gain_pct
        self._validate_params()

    def _validate_params(self) -> None:
        self.slope_window = _validate_positive_int(self.slope_window, "slope_window")
        self.atr_period = _validate_positive_int(self.atr_period, "atr_period")
        self.min_long_slope_atr = _validate_finite_float(
            self.min_long_slope_atr, "min_long_slope_atr"
        )
        self.min_short_slope_atr = _validate_finite_float(
            self.min_short_slope_atr, "min_short_slope_atr"
        )
        self.min_spread_atr = _validate_finite_float(
            self.min_spread_atr, "min_spread_atr", min_value=0.0
        )
        self.max_bull_days = _validate_positive_int(self.max_bull_days, "max_bull_days")
        self.max_bull_gain_pct = _validate_finite_float(
            self.max_bull_gain_pct, "max_bull_gain_pct", strict_positive=True
        )

    @property
    def name(self) -> str:
        return "DualLineTrend"

    @property
    def lookback_bars(self) -> int:
        return max(
            DualLineIndicator().lookback_bars + self.slope_window,
            int(self.atr_period) + 1,
        )

    @property
    def params(self) -> Dict[str, Any]:
        return {
            "slope_window": self.slope_window,
            "atr_period": self.atr_period,
            "min_long_slope_atr": self.min_long_slope_atr,
            "min_short_slope_atr": self.min_short_slope_atr,
            "min_spread_atr": self.min_spread_atr,
            "max_bull_days": self.max_bull_days,
            "max_bull_gain_pct": self.max_bull_gain_pct,
        }

    def get_required_fields(self) -> List[str]:
        return ["high", "low", "close"]

    def get_output_fields(self) -> List[str]:
        return [
            "long_short_slope_atr",
            "short_trend_slope_atr",
            "dual_line_spread_atr",
            "bull_zone_days",
            "bull_run_gain",
            "is_trend_aged",
            "is_dual_line_trend_healthy",
        ]

    def calculate(self, df: pd.DataFrame) -> pd.DataFrame:
        self._validate_params()
        df = df.copy()

        if "short_trend_line" in df.columns and "long_short_line" in df.columns:
            short_line = df["short_trend_line"].astype(float)
            long_line = df["long_short_line"].astype(float)
        else:
            dual = DualLineIndicator().calculate(df)
            short_line = dual["short_trend_line"].astype(float)
            long_line = dual["long_short_line"].astype(float)

        high = df["high"].astype(float)
        low = df["low"].astype(float)
        close = df["close"].astype(float)
        prev_close = close.shift(1)
        ohlc_valid = high.notna() & low.notna() & close.notna()

        tr = (
            pd.concat(
                [
                    (high - low).abs(),
                    (high - prev_close).abs(),
                    (low - prev_close).abs(),
                ],
                axis=1,
            )
            .max(axis=1)
            .where(ohlc_valid)
        )
        atr = tr.rolling(window=self.atr_period, min_periods=self.atr_period).mean()
        atr_pos = atr.where(atr > 0)
        denom = float(self.slope_window) * atr_pos

        long_slope = (long_line - long_line.shift(self.slope_window)) / denom
        short_slope = (short_line - short_line.shift(self.slope_window)) / denom
        spread = (short_line - long_line) / atr_pos

        in_bull_arr = (short_line > long_line).fillna(False).to_numpy(dtype=bool)
        close_arr = close.to_numpy(dtype=float)
        high_arr = high.to_numpy(dtype=float)
        n = len(df)
        bull_days_arr = np.zeros(n, dtype=np.int64)
        bull_gain_arr = np.zeros(n, dtype=float)

        days = 0
        run_base = np.nan
        run_peak = np.nan
        for i in range(n):
            c_val = close_arr[i]
            h_val = high_arr[i]
            if not in_bull_arr[i] or not math.isfinite(c_val) or c_val <= 0.0:
                days = 0
                run_base = np.nan
                run_peak = np.nan
                continue
            peak_candidate = h_val if math.isfinite(h_val) else c_val
            if days == 0:
                run_base = c_val
                run_peak = peak_candidate
            else:
                run_base = min(run_base, c_val)
                run_peak = max(run_peak, peak_candidate)
            days += 1
            bull_days_arr[i] = days
            bull_gain_arr[i] = max(0.0, (run_peak - run_base) / run_base)

        bull_days = pd.Series(bull_days_arr, index=df.index, dtype="int64")
        bull_gain = pd.Series(bull_gain_arr, index=df.index, dtype=float)

        valid = (
            short_line.notna()
            & long_line.notna()
            & short_line.shift(self.slope_window).notna()
            & long_line.shift(self.slope_window).notna()
            & atr.notna()
            & (atr > 0)
        )

        is_aged = (bull_days > self.max_bull_days) & (bull_gain >= self.max_bull_gain_pct)
        is_healthy = (
            (short_line > long_line)
            & (long_slope >= self.min_long_slope_atr)
            & (short_slope >= self.min_short_slope_atr)
            & (spread >= self.min_spread_atr)
            & (~is_aged)
        )

        df["long_short_slope_atr"] = long_slope
        df["short_trend_slope_atr"] = short_slope
        df["dual_line_spread_atr"] = spread
        df["bull_zone_days"] = bull_days
        df["bull_run_gain"] = bull_gain
        df["is_trend_aged"] = is_aged.astype("boolean").where(valid)
        df["is_dual_line_trend_healthy"] = is_healthy.astype("boolean").where(valid)

        return df
