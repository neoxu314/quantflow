"""Tests for MACDDepthIndicator."""

import numpy as np
import pandas as pd
import pytest

from quantflow.indicators.composer import IndicatorComposer
from quantflow.indicators.custom import MACDDepthIndicator
from quantflow.indicators.standard import MACDIndicator


def _make_macd_df(macd_values):
    n = len(macd_values)
    return pd.DataFrame(
        {
            "close": [100.0 + i * 0.1 for i in range(n)],
            "MACD": macd_values,
        }
    )


class TestMACDDepthIndicator:
    def test_metadata(self):
        ind = MACDDepthIndicator()
        assert ind.name == "MACDDepth"
        assert ind.params == {"lookback_days": 10, "threshold_m": 0.5}
        assert ind.lookback_bars == MACDIndicator().lookback_bars + 10
        assert ind.get_required_fields() == ["close"]
        assert ind.get_output_fields() == [
            "macd_prev_max_abs",
            "macd_depth_threshold",
            "is_macd_deep_oversold",
        ]

    @pytest.mark.parametrize("bad_days", [0, -1, 1.5, True, False, "10"])
    def test_invalid_lookback_days_raises(self, bad_days):
        with pytest.raises(ValueError, match="lookback_days"):
            MACDDepthIndicator(lookback_days=bad_days)

    @pytest.mark.parametrize(
        "bad_m",
        [0.0, 1.0, -0.1, 1.2, float("nan"), float("inf"), True, False, "0.5"],
    )
    def test_invalid_threshold_m_raises(self, bad_m):
        with pytest.raises(ValueError, match="threshold_m"):
            MACDDepthIndicator(threshold_m=bad_m)

    def test_strictly_prior_window_excludes_day_t_and_warms_up(self):
        # Prior 10 days [0..9] have max |MACD| = 2.0.
        # Day 10 has a huge drop (-10.0) that must NOT inflate day 10's own prev_max_abs,
        # and MUST appear in day 11's prev_max_abs.
        values = [1.0, -2.0, 0.5, 1.5, -1.0, 0.2, -0.3, 0.4, 1.2, -0.8, -10.0, -6.0]
        df = _make_macd_df(values)
        ind = MACDDepthIndicator(lookback_days=10, threshold_m=0.5)
        res = ind.calculate(df)

        # First 10 rows (0..9) do not have 10 prior bars
        assert res["macd_prev_max_abs"].iloc[:10].isna().all()
        assert res["macd_depth_threshold"].iloc[:10].isna().all()
        assert res["is_macd_deep_oversold"].iloc[:10].isna().all()

        # Row 10 uses rows 0..9 -> prev_max_abs = 2.0, threshold = -1.0
        assert res["macd_prev_max_abs"].iloc[10] == pytest.approx(2.0)
        assert res["macd_depth_threshold"].iloc[10] == pytest.approx(-1.0)
        assert bool(res["is_macd_deep_oversold"].iloc[10]) is True

        # Row 11 uses rows 1..10 -> prev_max_abs = 10.0, threshold = -5.0
        assert res["macd_prev_max_abs"].iloc[11] == pytest.approx(10.0)
        assert res["macd_depth_threshold"].iloc[11] == pytest.approx(-5.0)
        assert bool(res["is_macd_deep_oversold"].iloc[11]) is True

    def test_strict_inequality_boundary_and_positive_macd(self):
        # Prior 10 bars max abs = 2.0, m = 0.5 -> threshold = -1.0
        base = [2.0] + [0.5] * 9
        # Equal to threshold (-1.0) -> False; strictly below (-1.0001) -> True;
        # positive (+1.5) -> False
        for macd_t, expected in [(-1.0, False), (-1.0001, True), (1.5, False)]:
            df = _make_macd_df(base + [macd_t])
            res = MACDDepthIndicator(lookback_days=10, threshold_m=0.5).calculate(df)
            assert res["macd_depth_threshold"].iloc[10] == pytest.approx(-1.0)
            assert bool(res["is_macd_deep_oversold"].iloc[10]) is expected

    def test_flat_zero_prior_bars_does_not_trigger(self):
        df = _make_macd_df([0.0] * 10 + [-0.01])
        res = MACDDepthIndicator(lookback_days=10, threshold_m=0.5).calculate(df)
        assert res["macd_prev_max_abs"].iloc[10] == pytest.approx(0.0)
        assert res["macd_depth_threshold"].iloc[10] == pytest.approx(0.0)
        assert pd.notna(res["is_macd_deep_oversold"].iloc[10])
        assert bool(res["is_macd_deep_oversold"].iloc[10]) is False

    def test_higher_m_is_more_selective(self):
        # Prior 10 max abs = 2.0; today = -1.1
        # At m=0.3 threshold=-0.6 (-1.1 < -0.6 -> True)
        # At m=0.8 threshold=-1.6 (-1.1 < -1.6 -> False)
        df = _make_macd_df([2.0] + [0.1] * 9 + [-1.1])
        res_loose = MACDDepthIndicator(lookback_days=10, threshold_m=0.3).calculate(df)
        res_strict = MACDDepthIndicator(lookback_days=10, threshold_m=0.8).calculate(df)
        assert bool(res_loose["is_macd_deep_oversold"].iloc[10]) is True
        assert bool(res_strict["is_macd_deep_oversold"].iloc[10]) is False

    def test_standalone_raw_close_matches_composer(self):
        rng = np.random.default_rng(7)
        close = 100.0 + np.cumsum(rng.normal(0.0, 1.5, size=80))
        df = pd.DataFrame({"close": close})
        original = df.copy()

        standalone = MACDDepthIndicator().calculate(df)
        composed = IndicatorComposer([MACDIndicator(), MACDDepthIndicator()]).compose(df)

        pd.testing.assert_frame_equal(df, original)
        assert "MACD" not in standalone.columns
        pd.testing.assert_series_equal(
            standalone["macd_prev_max_abs"], composed["macd_prev_max_abs"]
        )
        pd.testing.assert_series_equal(
            standalone["macd_depth_threshold"], composed["macd_depth_threshold"]
        )
        pd.testing.assert_series_equal(
            standalone["is_macd_deep_oversold"], composed["is_macd_deep_oversold"]
        )
