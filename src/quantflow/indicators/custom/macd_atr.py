"""MACD ATR-normalized Indicator implementation."""

from __future__ import annotations

import math
from typing import Any, Dict, List

import pandas as pd

from quantflow.indicators.base import IndicatorBase
from quantflow.indicators.standard.macd import MACDIndicator


class MACDATRIndicator(IndicatorBase):
    """Compare today's MACD histogram against trailing Average True Range.

    Marks days where the MACD histogram drops strictly below
    ``-threshold_k * ATR[t-atr_period .. t-1]`` with a strictly positive
    prior ATR, excluding day ``t`` from the trailing ATR window.
    """

    def __init__(self, atr_period: int = 14, threshold_k: float = 0.5):
        self.atr_period = atr_period
        self.threshold_k = threshold_k
        self._validate_params()
        self.threshold_k = float(self.threshold_k)

    def _validate_params(self) -> None:
        if (
            not isinstance(self.atr_period, int)
            or isinstance(self.atr_period, bool)
            or self.atr_period < 1
        ):
            raise ValueError(
                f"atr_period must be an integer >= 1, got {self.atr_period!r}"
            )
        if (
            not isinstance(self.threshold_k, (int, float))
            or isinstance(self.threshold_k, bool)
            or not math.isfinite(self.threshold_k)
            or float(self.threshold_k) <= 0.0
        ):
            raise ValueError(
                f"threshold_k must be a finite number > 0, got {self.threshold_k!r}"
            )

    @property
    def name(self) -> str:
        return "MACDATR"

    @property
    def lookback_bars(self) -> int:
        return max(MACDIndicator().lookback_bars, int(self.atr_period) + 1)

    @property
    def params(self) -> Dict[str, Any]:
        return {
            "atr_period": self.atr_period,
            "threshold_k": float(self.threshold_k),
        }

    def get_required_fields(self) -> List[str]:
        return ["high", "low", "close"]

    def get_output_fields(self) -> List[str]:
        return [
            "macd_prev_atr",
            "macd_atr_threshold",
            "is_macd_atr_oversold",
        ]

    def calculate(self, df: pd.DataFrame) -> pd.DataFrame:
        self._validate_params()
        df = df.copy()

        if "MACD" in df.columns:
            macd = df["MACD"].astype(float)
        else:
            macd = MACDIndicator().calculate(df)["MACD"].astype(float)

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
        prev_atr = (
            tr.rolling(window=self.atr_period, min_periods=self.atr_period)
            .mean()
            .shift(1)
        )
        threshold = -float(self.threshold_k) * prev_atr
        valid = macd.notna() & prev_atr.notna()
        is_deep = (macd < threshold) & (prev_atr > 0)

        df["macd_prev_atr"] = prev_atr
        df["macd_atr_threshold"] = threshold
        df["is_macd_atr_oversold"] = is_deep.astype("boolean").where(valid)

        return df
