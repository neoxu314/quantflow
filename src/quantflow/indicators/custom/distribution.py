"""A-share main-force distribution pattern indicator (S1~S5 + cooldown)."""

from __future__ import annotations

import math
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from quantflow.indicators.base import IndicatorBase


class DistributionIndicator(IndicatorBase):
    """Detect five A-share main-force distribution patterns and cooldown state.

    Patterns:
    - S1: Extreme-volume large bear candle at a new high after acceleration.
    - S2: Heavy-volume large bear candle at a lower secondary peak after a recent high.
    - S3: Consecutive down days with escalating volume after a new high.
    - S4: Double-top (M-top) with heavy-volume bear candles at both peaks.
    - S5: High-level wide range where bear candles dominate bull candles in body/volume.
    """

    def __init__(
        self,
        cooldown_days: int = 30,
        cooldown_reclaim_enabled: bool = True,
        cooldown_reclaim_vol_ratio: float = 1.2,
        ma_short: int = 20,
        ma_long: int = 60,
        rally_window: int = 20,
        min_rally_pct: float = 0.15,
        ma60_dev_min: float = 0.10,
        ma60_dev_strong: float = 0.15,
        atr_period: int = 14,
        vol_ma_period: int = 20,
        vol_high_window: int = 60,
        big_bear_min_pct: float = 0.025,
        big_bear_atr_mult: float = 1.2,
        big_bear_abs_pct: float = 0.05,
        upper_shadow_drop_pct: float = 0.08,
        heavy_vol_ratio: float = 1.8,
        heavy_vol_ma5_ratio: float = 1.6,
        heavy_vol_ma60_ratio: float = 1.8,
        heavy_vol_ma20_floor: float = 1.2,
        extreme_vol_ratio: float = 2.5,
        peak_window: int = 20,
        accel_days: int = 5,
        accel_min_pct: float = 0.08,
        s2_min_gap: int = 1,
        s2_max_gap: int = 15,
        s2_lower_tol: float = 0.08,
        min_pullback_pct: float = 0.05,
        s3_down_days: int = 3,
        s3_vol_ratio: float = 1.3,
        s3_peak_lookback: int = 10,
        s3_sustained_vol_ma60_ratio: float = 1.3,
        s3_sustained_vol_ma20_floor: float = 0.80,
        s3_sustained_min_drop_pct: float = 0.06,
        s3_sustained_bull_vol_ratio: float = 0.95,
        s4_min_gap: int = 5,
        s4_max_gap: int = 30,
        s4_peak_tol: float = 0.04,
        s5_window: int = 10,
        s5_min_amplitude: float = 0.10,
        s5_min_side_bars: int = 3,
        s5_body_ratio: float = 1.3,
        s5_vol_ratio: float = 1.3,
        s5_body_strong_ratio: float = 1.6,
        s5_vol_floor_ratio: float = 0.85,
        enable_s1: bool = True,
        enable_s2: bool = True,
        enable_s3: bool = True,
        enable_s4: bool = True,
        enable_s5: bool = True,
    ):
        self.cooldown_days = cooldown_days
        self.cooldown_reclaim_enabled = cooldown_reclaim_enabled
        self.cooldown_reclaim_vol_ratio = cooldown_reclaim_vol_ratio
        self.ma_short = ma_short
        self.ma_long = ma_long
        self.rally_window = rally_window
        self.min_rally_pct = min_rally_pct
        self.ma60_dev_min = ma60_dev_min
        self.ma60_dev_strong = ma60_dev_strong
        self.atr_period = atr_period
        self.vol_ma_period = vol_ma_period
        self.vol_high_window = vol_high_window
        self.big_bear_min_pct = big_bear_min_pct
        self.big_bear_atr_mult = big_bear_atr_mult
        self.big_bear_abs_pct = big_bear_abs_pct
        self.upper_shadow_drop_pct = upper_shadow_drop_pct
        self.heavy_vol_ratio = heavy_vol_ratio
        self.heavy_vol_ma5_ratio = heavy_vol_ma5_ratio
        self.heavy_vol_ma60_ratio = heavy_vol_ma60_ratio
        self.heavy_vol_ma20_floor = heavy_vol_ma20_floor
        self.extreme_vol_ratio = extreme_vol_ratio
        self.peak_window = peak_window
        self.accel_days = accel_days
        self.accel_min_pct = accel_min_pct
        self.s2_min_gap = s2_min_gap
        self.s2_max_gap = s2_max_gap
        self.s2_lower_tol = s2_lower_tol
        self.min_pullback_pct = min_pullback_pct
        self.s3_down_days = s3_down_days
        self.s3_vol_ratio = s3_vol_ratio
        self.s3_peak_lookback = s3_peak_lookback
        self.s3_sustained_vol_ma60_ratio = s3_sustained_vol_ma60_ratio
        self.s3_sustained_vol_ma20_floor = s3_sustained_vol_ma20_floor
        self.s3_sustained_min_drop_pct = s3_sustained_min_drop_pct
        self.s3_sustained_bull_vol_ratio = s3_sustained_bull_vol_ratio
        self.s4_min_gap = s4_min_gap
        self.s4_max_gap = s4_max_gap
        self.s4_peak_tol = s4_peak_tol
        self.s5_window = s5_window
        self.s5_min_amplitude = s5_min_amplitude
        self.s5_min_side_bars = s5_min_side_bars
        self.s5_body_ratio = s5_body_ratio
        self.s5_vol_ratio = s5_vol_ratio
        self.s5_body_strong_ratio = s5_body_strong_ratio
        self.s5_vol_floor_ratio = s5_vol_floor_ratio
        self.enable_s1 = enable_s1
        self.enable_s2 = enable_s2
        self.enable_s3 = enable_s3
        self.enable_s4 = enable_s4
        self.enable_s5 = enable_s5
        self._validate_params()

    @staticmethod
    def _check_int(name: str, value: Any, minimum: int = 1) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")

    @staticmethod
    def _check_float(
        name: str,
        value: Any,
        *,
        positive: bool = True,
        upper_lt_one: bool = False,
    ) -> None:
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            raise ValueError(f"{name} must be a finite number, got {value!r}")
        val = float(value)
        if positive and val <= 0.0:
            raise ValueError(f"{name} must be > 0, got {value!r}")
        if not positive and val < 0.0:
            raise ValueError(f"{name} must be >= 0, got {value!r}")
        if upper_lt_one and val >= 1.0:
            raise ValueError(f"{name} must be < 1, got {value!r}")

    def _validate_params(self) -> None:
        for name, minimum in (
            ("cooldown_days", 1),
            ("ma_short", 1),
            ("ma_long", 1),
            ("rally_window", 1),
            ("atr_period", 1),
            ("vol_ma_period", 1),
            ("vol_high_window", 1),
            ("peak_window", 1),
            ("accel_days", 1),
            ("s2_min_gap", 1),
            ("s3_down_days", 2),
            ("s4_min_gap", 2),
            ("s5_window", 4),
            ("s5_min_side_bars", 1),
        ):
            self._check_int(name, getattr(self, name), minimum)

        self._check_int("s2_max_gap", self.s2_max_gap, self.s2_min_gap)
        self._check_int("s3_peak_lookback", self.s3_peak_lookback, self.s3_down_days)
        self._check_int("s4_max_gap", self.s4_max_gap, self.s4_min_gap)

        for name in (
            "min_rally_pct",
            "ma60_dev_min",
            "ma60_dev_strong",
            "big_bear_min_pct",
            "big_bear_atr_mult",
            "big_bear_abs_pct",
            "upper_shadow_drop_pct",
            "cooldown_reclaim_vol_ratio",
            "heavy_vol_ratio",
            "heavy_vol_ma5_ratio",
            "heavy_vol_ma60_ratio",
            "heavy_vol_ma20_floor",
            "extreme_vol_ratio",
            "accel_min_pct",
            "s3_vol_ratio",
            "s3_sustained_vol_ma60_ratio",
            "s3_sustained_vol_ma20_floor",
            "s3_sustained_min_drop_pct",
            "s3_sustained_bull_vol_ratio",
            "s5_min_amplitude",
            "s5_body_ratio",
            "s5_vol_ratio",
            "s5_body_strong_ratio",
            "s5_vol_floor_ratio",
        ):
            self._check_float(name, getattr(self, name), positive=True)

        for name in ("s2_lower_tol", "min_pullback_pct", "s4_peak_tol"):
            self._check_float(name, getattr(self, name), positive=True, upper_lt_one=True)

        for name in (
            "cooldown_reclaim_enabled",
            "enable_s1",
            "enable_s2",
            "enable_s3",
            "enable_s4",
            "enable_s5",
        ):
            val = getattr(self, name)
            if not isinstance(val, bool):
                raise ValueError(f"{name} must be a bool, got {val!r}")

    @property
    def name(self) -> str:
        return "Distribution"

    @property
    def lookback_bars(self) -> int:
        return (
            max(
                int(self.ma_long),
                int(self.vol_high_window),
                int(self.rally_window) + 1,
                int(self.peak_window) + 1,
                int(self.atr_period) + 1,
                int(self.vol_ma_period) + 1,
                int(self.s2_max_gap) + 1,
                int(self.s3_peak_lookback) + 1,
                int(self.s4_max_gap) + 1,
                int(self.s5_window),
                int(self.s3_down_days) + 2,
            )
            + int(self.cooldown_days)
        )

    @property
    def params(self) -> Dict[str, Any]:
        return {
            "cooldown_days": self.cooldown_days,
            "cooldown_reclaim_enabled": self.cooldown_reclaim_enabled,
            "cooldown_reclaim_vol_ratio": float(self.cooldown_reclaim_vol_ratio),
            "ma_short": self.ma_short,
            "ma_long": self.ma_long,
            "rally_window": self.rally_window,
            "min_rally_pct": float(self.min_rally_pct),
            "ma60_dev_min": float(self.ma60_dev_min),
            "ma60_dev_strong": float(self.ma60_dev_strong),
            "atr_period": self.atr_period,
            "vol_ma_period": self.vol_ma_period,
            "vol_high_window": self.vol_high_window,
            "big_bear_min_pct": float(self.big_bear_min_pct),
            "big_bear_atr_mult": float(self.big_bear_atr_mult),
            "big_bear_abs_pct": float(self.big_bear_abs_pct),
            "upper_shadow_drop_pct": float(self.upper_shadow_drop_pct),
            "heavy_vol_ratio": float(self.heavy_vol_ratio),
            "heavy_vol_ma5_ratio": float(self.heavy_vol_ma5_ratio),
            "heavy_vol_ma60_ratio": float(self.heavy_vol_ma60_ratio),
            "heavy_vol_ma20_floor": float(self.heavy_vol_ma20_floor),
            "extreme_vol_ratio": float(self.extreme_vol_ratio),
            "peak_window": self.peak_window,
            "accel_days": self.accel_days,
            "accel_min_pct": float(self.accel_min_pct),
            "s2_min_gap": self.s2_min_gap,
            "s2_max_gap": self.s2_max_gap,
            "s2_lower_tol": float(self.s2_lower_tol),
            "min_pullback_pct": float(self.min_pullback_pct),
            "s3_down_days": self.s3_down_days,
            "s3_vol_ratio": float(self.s3_vol_ratio),
            "s3_peak_lookback": self.s3_peak_lookback,
            "s3_sustained_vol_ma60_ratio": float(self.s3_sustained_vol_ma60_ratio),
            "s3_sustained_vol_ma20_floor": float(self.s3_sustained_vol_ma20_floor),
            "s3_sustained_min_drop_pct": float(self.s3_sustained_min_drop_pct),
            "s3_sustained_bull_vol_ratio": float(self.s3_sustained_bull_vol_ratio),
            "s4_min_gap": self.s4_min_gap,
            "s4_max_gap": self.s4_max_gap,
            "s4_peak_tol": float(self.s4_peak_tol),
            "s5_window": self.s5_window,
            "s5_min_amplitude": float(self.s5_min_amplitude),
            "s5_min_side_bars": self.s5_min_side_bars,
            "s5_body_ratio": float(self.s5_body_ratio),
            "s5_vol_ratio": float(self.s5_vol_ratio),
            "s5_body_strong_ratio": float(self.s5_body_strong_ratio),
            "s5_vol_floor_ratio": float(self.s5_vol_floor_ratio),
            "enable_s1": self.enable_s1,
            "enable_s2": self.enable_s2,
            "enable_s3": self.enable_s3,
            "enable_s4": self.enable_s4,
            "enable_s5": self.enable_s5,
        }

    def get_required_fields(self) -> List[str]:
        return ["open", "high", "low", "close", "volume"]

    def get_output_fields(self) -> List[str]:
        return [
            "dist_s1",
            "dist_s2",
            "dist_s3",
            "dist_s4",
            "dist_s5",
            "is_distribution_signal",
            "in_distribution_cooldown",
        ]

    def _detect_s1(
        self,
        high: pd.Series,
        close: pd.Series,
        is_new_high: pd.Series,
        is_uptrend_peak: pd.Series,
        is_extreme_bear: pd.Series,
    ) -> pd.Series:
        base_close = close.shift(self.accel_days)
        accel_ok = (
            base_close.notna()
            & (base_close > 0)
            & ((high / base_close - 1.0) >= self.accel_min_pct)
        )
        return (is_new_high & is_uptrend_peak & accel_ok & is_extreme_bear).fillna(False).astype(
            bool
        )

    def _detect_s2(
        self,
        high: pd.Series,
        is_new_high: pd.Series,
        is_uptrend_peak: pd.Series,
        is_heavy_bear: pd.Series,
    ) -> pd.Series:
        n = len(high)
        out = np.zeros(n, dtype=bool)
        high_arr = high.to_numpy(dtype=float)
        new_high_arr = is_new_high.to_numpy(dtype=bool)
        uptrend_arr = is_uptrend_peak.to_numpy(dtype=bool)
        heavy_arr = is_heavy_bear.to_numpy(dtype=bool)

        for t in range(self.s2_min_gap, n):
            if not heavy_arr[t]:
                continue
            cur_high = high_arr[t]
            if not np.isfinite(cur_high):
                continue
            start = max(0, t - self.s2_max_gap)
            end = t - self.s2_min_gap + 1
            win_highs = high_arr[start:end]
            if np.all(np.isnan(win_highs)):
                continue
            left_idx = start + int(np.nanargmax(win_highs))
            if not (uptrend_arr[left_idx] and new_high_arr[left_idx]):
                continue
            left_high = high_arr[left_idx]
            if not np.isfinite(left_high) or left_high <= 0:
                continue
            if left_high * (1.0 - self.s2_lower_tol) <= cur_high < left_high:
                out[t] = True

        return pd.Series(out, index=high.index, dtype=bool)

    def _detect_s3(
        self,
        close: pd.Series,
        volume: pd.Series,
        pos_vol: pd.Series,
        prev_vol_ma: pd.Series,
        prev_vol_ma60: pd.Series,
        is_bear: pd.Series,
        is_bull: pd.Series,
        is_new_high: pd.Series,
        is_uptrend_peak: pd.Series,
    ) -> pd.Series:
        d = self.s3_down_days
        down_flag = (close < close.shift(1)).astype(int)
        vol_up_flag = (volume > volume.shift(1)).astype(int)
        bear_int = is_bear.astype(int)
        vol_above_ma = prev_vol_ma.notna() & (prev_vol_ma > 0) & (
            volume >= self.s3_vol_ratio * prev_vol_ma
        )
        peak_flag = (is_new_high & is_uptrend_peak).fillna(False).astype(int)

        # Branch 1: strict d-day close decline with strictly escalating volume
        down_streak = down_flag.rolling(window=d, min_periods=d).sum().eq(d)
        bear_count = bear_int.rolling(window=d, min_periods=d).sum() >= max(2, d - 1)
        vol_escalating = vol_up_flag.rolling(window=d - 1, min_periods=d - 1).sum().eq(d - 1)
        peak_strict = (
            peak_flag.shift(d - 1, fill_value=0)
            .rolling(window=5, min_periods=1)
            .max()
            > 0
        )
        strict_s3 = (
            down_streak & bear_count & is_bear & vol_escalating & vol_above_ma & peak_strict
        )

        # Branch 2: extended (d+1)-day persistent slide with volume surge at the end
        ext_d = d + 1
        ext_down = down_flag.rolling(window=ext_d, min_periods=ext_d).sum().eq(ext_d)
        ext_bear = is_bear & (bear_int.rolling(window=ext_d, min_periods=ext_d).sum() >= d)
        ext_vol = (
            vol_above_ma
            & (volume > volume.shift(1))
            & (volume > volume.shift(2))
        )
        ext_span = max(1, self.s3_peak_lookback - d + 1)
        peak_ext = (
            peak_flag.shift(d, fill_value=0)
            .rolling(window=ext_span, min_periods=1)
            .max()
            > 0
        )
        ext_s3 = ext_down & ext_bear & ext_vol & peak_ext

        # Branch 3: sustained high-volume step-down (without requiring strict daily escalation)
        bear_all = bear_int.rolling(window=d, min_periods=d).sum().eq(d)
        win_vol_mean = pos_vol.rolling(window=d, min_periods=d).mean()
        prev_d_close = close.shift(d)
        win_drop = 1.0 - close / prev_d_close.where(prev_d_close > 0)
        sustained_span = max(1, self.s3_peak_lookback - d + 2)
        peak_sustained = (
            peak_flag.shift(d - 1, fill_value=0)
            .rolling(window=sustained_span, min_periods=1)
            .max()
            > 0
        )
        bull_vol_sum = pos_vol.where(is_bull, 0.0).shift(1).rolling(window=10, min_periods=1).sum()
        bull_cnt = is_bull.astype(int).shift(1).rolling(window=10, min_periods=1).sum()
        prev_bull_vol = bull_vol_sum / bull_cnt.where(bull_cnt > 0)
        sustained_s3 = (
            down_streak
            & bear_all
            & peak_sustained
            & win_drop.notna()
            & (win_drop >= self.s3_sustained_min_drop_pct)
            & prev_vol_ma60.notna()
            & (prev_vol_ma60 > 0)
            & (win_vol_mean >= self.s3_sustained_vol_ma60_ratio * prev_vol_ma60)
            & prev_vol_ma.notna()
            & (prev_vol_ma > 0)
            & (win_vol_mean >= self.s3_sustained_vol_ma20_floor * prev_vol_ma)
            & prev_bull_vol.notna()
            & (prev_bull_vol > 0)
            & (win_vol_mean >= self.s3_sustained_bull_vol_ratio * prev_bull_vol)
        )

        return (strict_s3 | ext_s3 | sustained_s3).fillna(False).astype(bool)

    def _detect_s4(
        self,
        high: pd.Series,
        low: pd.Series,
        is_uptrend_peak: pd.Series,
        is_heavy_bear: pd.Series,
    ) -> pd.Series:
        n = len(high)
        out = np.zeros(n, dtype=bool)
        high_arr = high.to_numpy(dtype=float)
        low_arr = low.to_numpy(dtype=float)
        uptrend_arr = is_uptrend_peak.to_numpy(dtype=bool)
        heavy_arr = is_heavy_bear.to_numpy(dtype=bool)

        for t in range(self.s4_min_gap, n):
            if not heavy_arr[t]:
                continue
            start = max(0, t - self.s4_max_gap)
            end = t - self.s4_min_gap + 1
            win_highs = high_arr[start:end]
            if np.all(np.isnan(win_highs)):
                continue
            left_idx = start + int(np.nanargmax(win_highs))
            if not uptrend_arr[left_idx]:
                continue
            if not np.any(heavy_arr[left_idx : min(left_idx + 3, t - 1)]):
                continue
            left_high = high_arr[left_idx]
            if not np.isfinite(left_high) or left_high <= 0:
                continue
            right_slice = high_arr[max(0, t - 1) : t + 1]
            if np.all(np.isnan(right_slice)):
                continue
            peak_r = float(np.nanmax(right_slice))
            if abs(peak_r - left_high) / left_high > self.s4_peak_tol:
                continue
            trough_slice = low_arr[left_idx + 1 : t]
            if trough_slice.size == 0 or np.all(np.isnan(trough_slice)):
                continue
            trough = float(np.nanmin(trough_slice))
            ref_peak = min(left_high, peak_r)
            if trough <= ref_peak * (1.0 - self.min_pullback_pct) and peak_r > trough:
                out[t] = True

        return pd.Series(out, index=high.index, dtype=bool)

    def _detect_s5(
        self,
        open_: pd.Series,
        high: pd.Series,
        low: pd.Series,
        close: pd.Series,
        volume: pd.Series,
        ohlcv_valid: pd.Series,
        is_bear: pd.Series,
        is_bull: pd.Series,
        is_uptrend_peak: pd.Series,
    ) -> pd.Series:
        w = self.s5_window
        recent_uptrend = (
            is_uptrend_peak.astype(int).rolling(window=w + 5, min_periods=1).max() > 0
        )
        win_high = high.rolling(window=w, min_periods=w).max()
        win_low = low.rolling(window=w, min_periods=w).min()
        amp_ok = (
            win_high.notna()
            & win_low.notna()
            & (win_low > 0)
            & (((win_high - win_low) / win_low) >= self.s5_min_amplitude)
        )

        bear_cnt = is_bear.astype(int).rolling(window=w, min_periods=w).sum()
        bull_cnt = is_bull.astype(int).rolling(window=w, min_periods=w).sum()
        enough_bars = (bear_cnt >= self.s5_min_side_bars) & (
            bull_cnt >= self.s5_min_side_bars
        )

        body = (open_ - close).abs().where(ohlcv_valid, 0.0)
        bear_body_sum = body.where(is_bear, 0.0).rolling(window=w, min_periods=w).sum()
        bull_body_sum = body.where(is_bull, 0.0).rolling(window=w, min_periods=w).sum()
        bear_vol_sum = volume.where(is_bear, 0.0).rolling(window=w, min_periods=w).sum()
        bull_vol_sum = volume.where(is_bull, 0.0).rolling(window=w, min_periods=w).sum()

        bear_cnt_safe = bear_cnt.where(bear_cnt > 0)
        bull_cnt_safe = bull_cnt.where(bull_cnt > 0)
        bear_body_mean = bear_body_sum / bear_cnt_safe
        bull_body_mean = bull_body_sum / bull_cnt_safe
        bear_vol_mean = bear_vol_sum / bear_cnt_safe
        bull_vol_mean = bull_vol_sum / bull_cnt_safe

        valid_means = (bull_body_mean > 0) & (bull_vol_mean > 0)
        body_vol_dom = (bear_body_mean >= self.s5_body_ratio * bull_body_mean) & (
            bear_vol_mean >= self.s5_vol_ratio * bull_vol_mean
        )
        strong_body_dom = (
            bear_body_mean >= self.s5_body_strong_ratio * bull_body_mean
        ) & (bear_vol_mean >= self.s5_vol_floor_ratio * bull_vol_mean)

        return (
            recent_uptrend & amp_ok & enough_bars & valid_means & (body_vol_dom | strong_body_dom)
        ).fillna(False).astype(bool)

    def _compute_cooldown(
        self,
        is_dist: pd.Series,
        high: pd.Series,
        close: pd.Series,
        pos_vol: pd.Series,
        prev_vol_ma20: pd.Series,
        ohlcv_valid: pd.Series,
        is_bull: pd.Series,
    ) -> pd.Series:
        """Compute causal cooldown state with peak-anchored high-volume reclaim exit."""
        n = len(is_dist)
        wave_peak_raw = (
            high.where(ohlcv_valid)
            .rolling(window=self.peak_window, min_periods=1)
            .max()
            .to_numpy(dtype=float)
        )
        high_arr = high.to_numpy(dtype=float)
        close_arr = close.to_numpy(dtype=float)
        vol_arr = pos_vol.to_numpy(dtype=float)
        prev_ma20_arr = prev_vol_ma20.to_numpy(dtype=float)
        is_dist_arr = is_dist.to_numpy(dtype=bool)
        valid_arr = ohlcv_valid.to_numpy(dtype=bool)
        bull_arr = is_bull.to_numpy(dtype=bool)

        in_cooldown = np.zeros(n, dtype=bool)
        remaining = 0
        anchor_high = np.nan

        for t in range(n):
            if is_dist_arr[t]:
                cur_peak = wave_peak_raw[t]
                if not np.isfinite(cur_peak) and np.isfinite(high_arr[t]):
                    cur_peak = high_arr[t]
                if remaining > 0 and np.isfinite(anchor_high) and np.isfinite(cur_peak):
                    anchor_high = max(anchor_high, cur_peak)
                elif np.isfinite(cur_peak):
                    anchor_high = cur_peak
                remaining = self.cooldown_days
                in_cooldown[t] = True
                remaining -= 1
                if remaining <= 0:
                    remaining = 0
                    anchor_high = np.nan
            elif remaining > 0:
                reclaimed = False
                if (
                    self.cooldown_reclaim_enabled
                    and valid_arr[t]
                    and np.isfinite(anchor_high)
                    and np.isfinite(close_arr[t])
                    and close_arr[t] > anchor_high
                    and bull_arr[t]
                    and np.isfinite(vol_arr[t])
                    and np.isfinite(prev_ma20_arr[t])
                    and prev_ma20_arr[t] > 0.0
                    and vol_arr[t] >= self.cooldown_reclaim_vol_ratio * prev_ma20_arr[t]
                ):
                    reclaimed = True

                if reclaimed:
                    in_cooldown[t] = False
                    remaining = 0
                    anchor_high = np.nan
                else:
                    in_cooldown[t] = True
                    remaining -= 1
                    if remaining <= 0:
                        remaining = 0
                        anchor_high = np.nan
            else:
                anchor_high = np.nan

        return pd.Series(in_cooldown, index=is_dist.index, dtype=bool)

    def calculate(self, df: pd.DataFrame) -> pd.DataFrame:
        self._validate_params()
        df = df.copy()

        open_ = df["open"].astype(float)
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        close = df["close"].astype(float)
        volume = df["volume"].astype(float)

        ohlcv_valid = (
            open_.notna()
            & high.notna()
            & low.notna()
            & close.notna()
            & volume.notna()
        )
        is_bear = (ohlcv_valid & (close < open_)).fillna(False)
        is_bull = (ohlcv_valid & (close > open_)).fillna(False)

        prev_close = close.shift(1)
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
            .where(high.notna() & low.notna() & close.notna())
        )
        prev_atr = (
            tr.rolling(
                window=self.atr_period,
                min_periods=max(5, self.atr_period // 2),
            )
            .mean()
            .shift(1)
        )

        pos_vol = volume.where(volume > 0)
        prev_vol_ma = (
            pos_vol.shift(1)
            .rolling(
                window=self.vol_ma_period,
                min_periods=max(5, self.vol_ma_period // 2),
            )
            .mean()
        )
        prev_vol_ma5 = pos_vol.shift(1).rolling(window=5, min_periods=3).mean()
        prev_vol_ma60 = (
            pos_vol.shift(1)
            .rolling(
                window=self.vol_high_window,
                min_periods=max(10, self.vol_high_window // 2),
            )
            .mean()
        )
        prev_vol_max = (
            pos_vol.shift(1)
            .rolling(
                window=self.vol_high_window,
                min_periods=max(10, self.vol_high_window // 2),
            )
            .max()
        )

        ma_short_s = close.rolling(window=self.ma_short, min_periods=self.ma_short).mean()
        ma_long_s = close.rolling(window=self.ma_long, min_periods=self.ma_long).mean()
        prev_rally_low = (
            low.shift(1)
            .rolling(window=self.rally_window, min_periods=self.rally_window)
            .min()
        )

        ma60_dev = high / ma_long_s.where(ma_long_s > 0) - 1.0
        rally20 = high / prev_rally_low.where(prev_rally_low > 0) - 1.0
        is_uptrend_peak = (
            ohlcv_valid
            & ma_short_s.notna()
            & ma_long_s.notna()
            & (ma_long_s > 0)
            & (ma_short_s > ma_long_s)
            & (ma60_dev >= self.ma60_dev_min)
            & (
                (rally20.notna() & (rally20 >= self.min_rally_pct))
                | (ma60_dev >= self.ma60_dev_strong)
            )
        ).fillna(False)

        bear_body = (open_ - close).clip(lower=0.0)
        bear_body_pct = (bear_body / open_.where(open_ > 0)).fillna(0.0)
        close_drop_pct = ((prev_close - close) / prev_close.where(prev_close > 0)).fillna(0.0)
        upper_drop_pct = ((high - close) / high.where(high > 0)).fillna(0.0)
        atr_bear_ok = (
            (bear_body_pct >= self.big_bear_min_pct)
            & prev_atr.notna()
            & (prev_atr > 0)
            & (bear_body >= self.big_bear_atr_mult * prev_atr)
        )
        abs_bear_ok = bear_body_pct >= self.big_bear_abs_pct
        gap_bear_ok = (bear_body_pct >= self.big_bear_min_pct) & (
            close_drop_pct >= self.big_bear_abs_pct
        )
        shadow_bear_ok = (bear_body_pct >= self.big_bear_min_pct) & (
            upper_drop_pct >= self.upper_shadow_drop_pct
        )
        is_big_bear = (
            is_bear & (atr_bear_ok | abs_bear_ok | gap_bear_ok | shadow_bear_ok)
        ).fillna(False)

        vol_ma20_ok = prev_vol_ma.notna() & (prev_vol_ma > 0)
        vol_ma5_ok = prev_vol_ma5.notna() & (prev_vol_ma5 > 0)
        vol_ma60_ok = prev_vol_ma60.notna() & (prev_vol_ma60 > 0)
        heavy_ma20 = vol_ma20_ok & (volume >= self.heavy_vol_ratio * prev_vol_ma)
        heavy_ma5 = (
            vol_ma5_ok
            & vol_ma20_ok
            & (volume >= self.heavy_vol_ma5_ratio * prev_vol_ma5)
            & (volume >= self.heavy_vol_ma20_floor * prev_vol_ma)
        )
        heavy_ma60 = (
            vol_ma60_ok
            & vol_ma20_ok
            & (volume >= self.heavy_vol_ma60_ratio * prev_vol_ma60)
            & (volume >= self.heavy_vol_ma20_floor * prev_vol_ma)
            & (volume > volume.shift(1))
        )
        is_heavy_bear = (is_big_bear & (heavy_ma20 | heavy_ma5 | heavy_ma60)).fillna(
            False
        )

        is_extreme_bear = (
            is_big_bear
            & (
                (vol_ma20_ok & (volume >= self.extreme_vol_ratio * prev_vol_ma))
                | (
                    prev_vol_max.notna()
                    & (prev_vol_max > 0)
                    & (volume > prev_vol_max)
                )
            )
        ).fillna(False)

        prev_peak_high = (
            high.shift(1)
            .rolling(window=self.peak_window, min_periods=self.peak_window)
            .max()
        )
        is_new_high = (ohlcv_valid & prev_peak_high.notna() & (high >= prev_peak_high)).fillna(
            False
        )

        false_series = pd.Series(False, index=df.index, dtype=bool)
        s1 = (
            self._detect_s1(high, close, is_new_high, is_uptrend_peak, is_extreme_bear)
            if self.enable_s1
            else false_series
        )
        s2 = (
            self._detect_s2(high, is_new_high, is_uptrend_peak, is_heavy_bear)
            if self.enable_s2
            else false_series
        )
        s3 = (
            self._detect_s3(
                close,
                volume,
                pos_vol,
                prev_vol_ma,
                prev_vol_ma60,
                is_bear,
                is_bull,
                is_new_high,
                is_uptrend_peak,
            )
            if self.enable_s3
            else false_series
        )
        s4 = (
            self._detect_s4(high, low, is_uptrend_peak, is_heavy_bear)
            if self.enable_s4
            else false_series
        )
        s5 = (
            self._detect_s5(
                open_,
                high,
                low,
                close,
                volume,
                ohlcv_valid,
                is_bear,
                is_bull,
                is_uptrend_peak,
            )
            if self.enable_s5
            else false_series
        )

        is_dist = (s1 | s2 | s3 | s4 | s5).astype(bool)
        in_cooldown = self._compute_cooldown(
            is_dist,
            high,
            close,
            pos_vol,
            prev_vol_ma,
            ohlcv_valid,
            is_bull,
        )

        df["dist_s1"] = s1
        df["dist_s2"] = s2
        df["dist_s3"] = s3
        df["dist_s4"] = s4
        df["dist_s5"] = s5
        df["is_distribution_signal"] = is_dist
        df["in_distribution_cooldown"] = in_cooldown

        return df
