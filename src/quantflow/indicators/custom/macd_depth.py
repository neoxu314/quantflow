"""MACD Depth Indicator implementation."""

from __future__ import annotations

import math
from typing import Any, Dict, List

import pandas as pd

from quantflow.indicators.base import IndicatorBase
from quantflow.indicators.standard.macd import MACDIndicator


class MACDDepthIndicator(IndicatorBase):
    """Compare today's MACD histogram against the trailing peak magnitude.

    Marks days where the MACD histogram drops strictly below
    ``-threshold_m * max(|MACD[t-lookback_days .. t-1]|)`` with a strictly
    positive prior peak, excluding day ``t`` from the trailing window.
    """

    def __init__(self, lookback_days: int = 10, threshold_m: float = 0.5):
        self.lookback_days = lookback_days
        self.threshold_m = threshold_m
        self._validate_params()
        self.threshold_m = float(self.threshold_m)

    def _validate_params(self) -> None:
        if (
            not isinstance(self.lookback_days, int)
            or isinstance(self.lookback_days, bool)
            or self.lookback_days < 1
        ):
            raise ValueError(
                f"lookback_days must be an integer >= 1, got {self.lookback_days!r}"
            )
        if (
            not isinstance(self.threshold_m, (int, float))
            or isinstance(self.threshold_m, bool)
            or not math.isfinite(self.threshold_m)
            or not (0.0 < float(self.threshold_m) < 1.0)
        ):
            raise ValueError(
                f"threshold_m must be a finite number strictly in (0, 1), got {self.threshold_m!r}"
            )

    @property
    def name(self) -> str:
        return "MACDDepth"

    @property
    def lookback_bars(self) -> int:
        return MACDIndicator().lookback_bars + int(self.lookback_days)

    @property
    def params(self) -> Dict[str, Any]:
        return {
            "lookback_days": self.lookback_days,
            "threshold_m": float(self.threshold_m),
        }

    def get_required_fields(self) -> List[str]:
        return ["close"]

    def get_output_fields(self) -> List[str]:
        return [
            "macd_prev_max_abs",
            "macd_depth_threshold",
            "is_macd_deep_oversold",
        ]

    def calculate(self, df: pd.DataFrame) -> pd.DataFrame:
        self._validate_params()
        df = df.copy()

        if "MACD" in df.columns:
            macd = df["MACD"].astype(float)
        else:
            macd = MACDIndicator().calculate(df)["MACD"].astype(float)

        prev_max_abs = (
            macd.abs()
            .shift(1)
            .rolling(window=self.lookback_days, min_periods=self.lookback_days)
            .max()
        )
        threshold = -float(self.threshold_m) * prev_max_abs
        valid = macd.notna() & prev_max_abs.notna()
        is_deep = (macd < threshold) & (prev_max_abs > 0)

        df["macd_prev_max_abs"] = prev_max_abs
        df["macd_depth_threshold"] = threshold
        df["is_macd_deep_oversold"] = is_deep.astype("boolean").where(valid)

        return df
