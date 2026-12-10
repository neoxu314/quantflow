"""Tests for DualLineTrendIndicator (Option B slope & aging filter)."""

import numpy as np
import pandas as pd
import pytest

from quantflow.indicators.custom import DualLineTrendIndicator


def _make_trend_df(
    n: int = 30,
    *,
    short_step: float = 0.2,
    long_step: float = 0.2,
    spread: float = 6.0,
):
    """Build OHLC frame with precomputed DualLine columns and TR == 2.0 on every bar."""
    close = np.array([100.0 + i * long_step for i in range(n)], dtype=float)
    long_line = close - 4.0
    short_line = long_line + spread + np.arange(n, dtype=float) * (short_step - long_step)
    return pd.DataFrame(
        {
            "close": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "short_trend_line": short_line,
            "long_short_line": long_line,
        }
    )


class TestDualLineTrendIndicator:
    def test_metadata_and_lookback(self):
        ind = DualLineTrendIndicator()
        assert ind.name == "DualLineTrend"
        assert ind.lookback_bars == 119
        assert ind.get_required_fields() == ["high", "low", "close"]
        assert ind.get_output_fields() == [
            "long_short_slope_atr",
            "short_trend_slope_atr",
            "dual_line_spread_atr",
            "bull_zone_days",
            "bull_run_gain",
            "is_trend_aged",
            "is_dual_line_trend_healthy",
        ]

    def test_parameter_validation(self):
        with pytest.raises(ValueError):
            DualLineTrendIndicator(slope_window=0)
        with pytest.raises(ValueError):
            DualLineTrendIndicator(atr_period=True)
        with pytest.raises(ValueError):
            DualLineTrendIndicator(min_long_slope_atr=float("nan"))
        with pytest.raises(ValueError):
            DualLineTrendIndicator(min_spread_atr=-0.1)
        with pytest.raises(ValueError):
            DualLineTrendIndicator(max_bull_days=0)
        with pytest.raises(ValueError):
            DualLineTrendIndicator(max_bull_gain_pct=0.0)

    def test_healthy_uptrend_passes_and_flat_or_falling_long_line_fails(self):
        healthy = DualLineTrendIndicator().calculate(
            _make_trend_df(25, short_step=0.2, long_step=0.2)
        )
        assert bool(healthy["is_dual_line_trend_healthy"].iloc[-1]) is True
        assert healthy["long_short_slope_atr"].iloc[-1] > 0.05

        flat_long = DualLineTrendIndicator().calculate(
            _make_trend_df(25, short_step=0.1, long_step=0.0)
        )
        assert bool(flat_long["is_dual_line_trend_healthy"].iloc[-1]) is False

        falling_long = DualLineTrendIndicator().calculate(
            _make_trend_df(25, short_step=-0.05, long_step=-0.2)
        )
        assert bool(falling_long["is_dual_line_trend_healthy"].iloc[-1]) is False

    def test_option_b_allows_mild_short_dip_rejects_steep_dive_and_supports_option_a_override(self):
        # ATR == 2.0, slope_window == 5 -> denom == 10.0.
        # Bar 20..25: short_line drops by 0.16/bar => 5-bar change = -0.8 => short_slope = -0.08
        mild_df = _make_trend_df(26, short_step=0.2, long_step=0.2, spread=8.0)
        for i in range(21, 26):
            mild_df.loc[i, "short_trend_line"] = mild_df.loc[i - 1, "short_trend_line"] - 0.16

        res_option_b = DualLineTrendIndicator().calculate(mild_df)
        assert -0.10 < res_option_b["short_trend_slope_atr"].iloc[-1] < -0.05
        assert bool(res_option_b["is_dual_line_trend_healthy"].iloc[-1]) is True

        # Overriding min_short_slope_atr=0.0 enforces strict Option A
        res_option_a = DualLineTrendIndicator(min_short_slope_atr=0.0).calculate(mild_df)
        assert bool(res_option_a["is_dual_line_trend_healthy"].iloc[-1]) is False

        # Steep short dive: -0.5/bar => 5-bar change = -2.5 => short_slope = -0.25 (< -0.15)
        steep_df = _make_trend_df(26, short_step=0.2, long_step=0.2, spread=8.0)
        for i in range(21, 26):
            steep_df.loc[i, "short_trend_line"] = steep_df.loc[i - 1, "short_trend_line"] - 0.50
        res_steep = DualLineTrendIndicator().calculate(steep_df)
        assert res_steep["short_trend_slope_atr"].iloc[-1] < -0.15
        assert bool(res_steep["is_dual_line_trend_healthy"].iloc[-1]) is False

    def test_narrow_near_dead_cross_spread_fails(self):
        # ATR == 2.0, spread == 0.3 -> dual_line_spread_atr == 0.15 < min_spread_atr (0.2)
        narrow_df = _make_trend_df(25, short_step=0.2, long_step=0.2, spread=0.3)
        res = DualLineTrendIndicator().calculate(narrow_df)
        assert res["dual_line_spread_atr"].iloc[-1] < 0.2
        assert bool(res["is_dual_line_trend_healthy"].iloc[-1]) is False

    def test_joint_aging_filter_blocks_old_overextended_only(self):
        # 1) Old (>90 days) AND overextended (>=80% gain) -> aged & rejected
        old_hot = _make_trend_df(105, short_step=1.0, long_step=1.0, spread=6.0)
        res_hot = DualLineTrendIndicator().calculate(old_hot)
        assert res_hot["bull_zone_days"].iloc[-1] == 105
        assert res_hot["bull_run_gain"].iloc[-1] >= 0.80
        assert bool(res_hot["is_trend_aged"].iloc[-1]) is True
        assert bool(res_hot["is_dual_line_trend_healthy"].iloc[-1]) is False

        # 2) Old (>90 days) BUT slow steady climb (<80% gain) -> NOT aged, passes
        old_slow = _make_trend_df(105, short_step=0.2, long_step=0.2, spread=6.0)
        res_slow = DualLineTrendIndicator().calculate(old_slow)
        assert res_slow["bull_zone_days"].iloc[-1] == 105
        assert res_slow["bull_run_gain"].iloc[-1] < 0.80
        assert bool(res_slow["is_trend_aged"].iloc[-1]) is False
        assert bool(res_slow["is_dual_line_trend_healthy"].iloc[-1]) is True

        # 3) Young (<=90 days) EVEN with >80% gain -> NOT aged, passes
        young_hot = _make_trend_df(50, short_step=2.5, long_step=2.5, spread=6.0)
        res_young = DualLineTrendIndicator().calculate(young_hot)
        assert res_young["bull_zone_days"].iloc[-1] == 50
        assert res_young["bull_run_gain"].iloc[-1] >= 0.80
        assert bool(res_young["is_trend_aged"].iloc[-1]) is False
        assert bool(res_young["is_dual_line_trend_healthy"].iloc[-1]) is True

    def test_computes_dual_line_when_missing_and_handles_zero_atr_safely(self):
        dates = pd.date_range("2024-01-01", periods=130, freq="D")
        flat = pd.DataFrame(
            {
                "date": dates,
                "high": [100.0] * 130,
                "low": [100.0] * 130,
                "close": [100.0] * 130,
            }
        ).set_index("date")
        res = DualLineTrendIndicator().calculate(flat)
        assert res["is_dual_line_trend_healthy"].dtype == "boolean"
        assert pd.isna(res["is_dual_line_trend_healthy"].iloc[-1])
        assert pd.isna(res["is_trend_aged"].iloc[-1])
