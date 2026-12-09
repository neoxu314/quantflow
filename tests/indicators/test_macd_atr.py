"""Tests for MACDATRIndicator."""

import numpy as np
import pandas as pd
import pytest

from quantflow.indicators.composer import IndicatorComposer
from quantflow.indicators.custom import MACDATRIndicator
from quantflow.indicators.standard import MACDIndicator


def _make_ohlc_macd_df(highs, lows, closes, macd_values):
    return pd.DataFrame(
        {
            "high": highs,
            "low": lows,
            "close": closes,
            "MACD": macd_values,
        }
    )


class TestMACDATRIndicator:
    def test_metadata(self):
        ind = MACDATRIndicator()
        assert ind.name == "MACDATR"
        assert ind.params == {"atr_period": 14, "threshold_k": 0.5}
        assert ind.lookback_bars == max(MACDIndicator().lookback_bars, 15)
        assert ind.get_required_fields() == ["high", "low", "close"]
        assert ind.get_output_fields() == [
            "macd_prev_atr",
            "macd_atr_threshold",
            "is_macd_atr_oversold",
        ]

    @pytest.mark.parametrize("bad_period", [0, -1, 1.5, True, False, "14"])
    def test_invalid_atr_period_raises(self, bad_period):
        with pytest.raises(ValueError, match="atr_period"):
            MACDATRIndicator(atr_period=bad_period)

    @pytest.mark.parametrize(
        "bad_k",
        [0.0, -0.5, float("nan"), float("inf"), True, False, "0.5"],
    )
    def test_invalid_threshold_k_raises(self, bad_k):
        with pytest.raises(ValueError, match="threshold_k"):
            MACDATRIndicator(threshold_k=bad_k)

    def test_accepts_threshold_k_greater_than_or_equal_to_one(self):
        ind = MACDATRIndicator(atr_period=3, threshold_k=1.5)
        assert ind.threshold_k == 1.5

    def test_true_range_gaps_and_strictly_prior_window(self):
        # Rows 0..2: close=100, high=101, low=99 -> TR = 2.0 on every bar
        # Row 3 (t=3): huge gap down -> high=95, low=90, prev_close=100 -> TR = 10.0
        # Row 4 (t=4): high=92, low=90, prev_close=90 -> TR = 2.0
        highs = [101.0, 101.0, 101.0, 95.0, 92.0]
        lows = [99.0, 99.0, 99.0, 90.0, 90.0]
        closes = [100.0, 100.0, 100.0, 90.0, 91.0]
        macds = [0.0, 0.0, 0.0, -1.5, -3.0]

        df = _make_ohlc_macd_df(highs, lows, closes, macds)
        res = MACDATRIndicator(atr_period=3, threshold_k=0.5).calculate(df)

        # Warm-up rows 0..2 do not have 3 prior TR values
        assert res["macd_prev_atr"].iloc[:3].isna().all()
        assert res["macd_atr_threshold"].iloc[:3].isna().all()
        assert res["is_macd_atr_oversold"].iloc[:3].isna().all()

        # Row 3 uses TR[0..2] = [2.0, 2.0, 2.0] -> prev_atr = 2.0, threshold = -1.0
        # Day 3's own TR=10.0 must NOT dilute prev_atr[3]
        assert res["macd_prev_atr"].iloc[3] == pytest.approx(2.0)
        assert res["macd_atr_threshold"].iloc[3] == pytest.approx(-1.0)
        assert bool(res["is_macd_atr_oversold"].iloc[3]) is True

        # Row 4 uses TR[1..3] = [2.0, 2.0, 10.0] -> prev_atr = 14/3
        expected_atr_4 = (2.0 + 2.0 + 10.0) / 3.0
        assert res["macd_prev_atr"].iloc[4] == pytest.approx(expected_atr_4)
        assert res["macd_atr_threshold"].iloc[4] == pytest.approx(-0.5 * expected_atr_4)
        assert bool(res["is_macd_atr_oversold"].iloc[4]) is True

    def test_true_range_gap_up(self):
        # Row 0: high=101, low=99, close=100 (TR=2.0)
        # Row 1: gap up -> high=110, low=108, close=109 (|110-100|=10.0)
        # Row 2: high=110, low=108, close=109 (TR=2.0)
        highs = [101.0, 110.0, 110.0, 110.0]
        lows = [99.0, 108.0, 108.0, 108.0]
        closes = [100.0, 109.0, 109.0, 109.0]
        macds = [0.0, 0.0, 0.0, -4.0]
        df = _make_ohlc_macd_df(highs, lows, closes, macds)
        res = MACDATRIndicator(atr_period=3, threshold_k=0.5).calculate(df)
        expected_atr = (2.0 + 10.0 + 2.0) / 3.0
        assert res["macd_prev_atr"].iloc[3] == pytest.approx(expected_atr)

    def test_strict_inequality_boundary_and_positive_macd(self):
        # Prior 3 bars TR = 2.0 -> prev_atr = 2.0, k = 0.5 -> threshold = -1.0
        highs = [101.0, 101.0, 101.0, 101.0]
        lows = [99.0, 99.0, 99.0, 99.0]
        closes = [100.0, 100.0, 100.0, 100.0]
        for macd_t, expected in [(-1.0, False), (-1.0001, True), (1.5, False)]:
            df = _make_ohlc_macd_df(highs, lows, closes, [0.0, 0.0, 0.0, macd_t])
            res = MACDATRIndicator(atr_period=3, threshold_k=0.5).calculate(df)
            assert res["macd_atr_threshold"].iloc[3] == pytest.approx(-1.0)
            assert bool(res["is_macd_atr_oversold"].iloc[3]) is expected

    def test_flat_zero_range_does_not_trigger(self):
        flat = [100.0] * 4
        df = _make_ohlc_macd_df(flat, flat, flat, [0.0, 0.0, 0.0, -0.01])
        res = MACDATRIndicator(atr_period=3, threshold_k=0.5).calculate(df)
        assert res["macd_prev_atr"].iloc[3] == pytest.approx(0.0)
        assert res["macd_atr_threshold"].iloc[3] == pytest.approx(0.0)
        assert pd.notna(res["is_macd_atr_oversold"].iloc[3])
        assert bool(res["is_macd_atr_oversold"].iloc[3]) is False

    def test_higher_k_is_more_selective(self):
        highs = [101.0] * 4
        lows = [99.0] * 4
        closes = [100.0] * 4
        df = _make_ohlc_macd_df(highs, lows, closes, [0.0, 0.0, 0.0, -1.2])
        res_loose = MACDATRIndicator(atr_period=3, threshold_k=0.4).calculate(df)
        res_strict = MACDATRIndicator(atr_period=3, threshold_k=0.8).calculate(df)
        assert bool(res_loose["is_macd_atr_oversold"].iloc[3]) is True
        assert bool(res_strict["is_macd_atr_oversold"].iloc[3]) is False

    def test_standalone_raw_ohlc_matches_composer(self):
        rng = np.random.default_rng(11)
        close = 100.0 + np.cumsum(rng.normal(0.0, 1.5, size=80))
        high = close + rng.uniform(0.2, 2.0, size=80)
        low = close - rng.uniform(0.2, 2.0, size=80)
        df = pd.DataFrame({"high": high, "low": low, "close": close})
        original = df.copy()

        standalone = MACDATRIndicator().calculate(df)
        composed = IndicatorComposer([MACDIndicator(), MACDATRIndicator()]).compose(df)

        pd.testing.assert_frame_equal(df, original)
        assert "MACD" not in standalone.columns
        pd.testing.assert_series_equal(
            standalone["macd_prev_atr"], composed["macd_prev_atr"]
        )
        pd.testing.assert_series_equal(
            standalone["macd_atr_threshold"], composed["macd_atr_threshold"]
        )
        pd.testing.assert_series_equal(
            standalone["is_macd_atr_oversold"], composed["is_macd_atr_oversold"]
        )
