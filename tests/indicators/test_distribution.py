"""Tests for DistributionIndicator (S1~S5 + cooldown)."""

import numpy as np
import pandas as pd
import pytest

from quantflow.indicators.custom import DistributionIndicator


def _make_rally_df(total_bars: int = 100) -> pd.DataFrame:
    """Build a steady uptrend that transitions into an accelerated rally by bar 69."""
    opens, highs, lows, closes, volumes = [], [], [], [], []
    for i in range(total_bars):
        if i < 55:
            base = 10.0 + i * 0.04
        elif i < 70:
            # 15-bar acceleration: 12.20 -> 15.80
            base = 12.20 + (i - 54) * 0.24
        else:
            base = 15.80
        o = base - 0.05
        c = base + 0.05
        h = base + 0.15
        low_val = base - 0.15
        opens.append(o)
        highs.append(h)
        lows.append(low_val)
        closes.append(c)
        volumes.append(1000.0)
    return pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        }
    )


def _apply_s1_bar(df: pd.DataFrame, idx: int, *, fake_red: bool = False) -> pd.DataFrame:
    df = df.copy()
    prev_close = df.loc[idx - 1, "close"]
    if fake_red:
        # High open above prev_close, closes lower than open, still >= prev_close
        o = prev_close * 1.07
        c = prev_close * 1.02
        h = o + 0.1
        low_val = c - 0.1
    else:
        o = prev_close * 1.01
        c = o * 0.94
        h = o + 0.2
        low_val = c - 0.1
    df.loc[idx, ["open", "high", "low", "close", "volume"]] = [o, h, low_val, c, 3200.0]
    return df


class TestDistributionIndicator:
    def test_metadata_and_lookback(self):
        ind = DistributionIndicator()
        assert ind.name == "Distribution"
        assert ind.lookback_bars == 90
        assert ind.get_required_fields() == ["open", "high", "low", "close", "volume"]
        assert ind.get_output_fields() == [
            "dist_s1",
            "dist_s2",
            "dist_s3",
            "dist_s4",
            "dist_s5",
            "is_distribution_signal",
            "in_distribution_cooldown",
        ]
        assert ind.params["cooldown_days"] == 30
        assert ind.params["cooldown_reclaim_enabled"] is True
        assert ind.params["cooldown_reclaim_vol_ratio"] == 1.2
        assert ind.params["s3_sustained_vol_ma60_ratio"] == 1.3
        assert ind.params["s3_sustained_vol_ma20_floor"] == 0.8
        assert ind.params["s3_sustained_min_drop_pct"] == 0.06
        assert ind.params["s3_sustained_bull_vol_ratio"] == 0.95
        assert ind.params["enable_s1"] is True

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"cooldown_days": 0},
            {"cooldown_days": True},
            {"cooldown_reclaim_enabled": 1},
            {"cooldown_reclaim_vol_ratio": 0.0},
            {"cooldown_reclaim_vol_ratio": -1.0},
            {"s2_min_gap": 0},
            {"s2_min_gap": 10, "s2_max_gap": 5},
            {"s3_peak_lookback": 2},
            {"s3_sustained_vol_ma60_ratio": 0.0},
            {"s3_sustained_vol_ma20_floor": -0.5},
            {"s3_sustained_min_drop_pct": 0.0},
            {"s3_sustained_bull_vol_ratio": 0.0},
            {"s4_peak_tol": 1.0},
            {"min_pullback_pct": 0.0},
            {"heavy_vol_ratio": -1.0},
            {"enable_s1": "yes"},
        ],
    )
    def test_invalid_params_raise(self, kwargs):
        with pytest.raises(ValueError):
            DistributionIndicator(**kwargs)

    def test_s1_triggers_and_treats_fake_red_as_bear_candle(self):
        base = _make_rally_df(95)
        df_s1 = _apply_s1_bar(base, 70, fake_red=False)
        res = DistributionIndicator().calculate(df_s1)
        assert bool(res["dist_s1"].iloc[70]) is True
        assert bool(res["is_distribution_signal"].iloc[70]) is True

        # High-open low-close "fake red" (close > prev_close, but close < open) must trigger S1
        df_fake_red = _apply_s1_bar(base, 70, fake_red=True)
        assert df_fake_red.loc[70, "close"] > df_fake_red.loc[69, "close"]
        res_fake = DistributionIndicator().calculate(df_fake_red)
        assert bool(res_fake["dist_s1"].iloc[70]) is True

        # Without extreme volume (neither >= 2.5x MA20 nor 60-day volume high),
        # S1 must NOT trigger
        df_low_vol = df_s1.copy()
        df_low_vol.loc[20, "volume"] = 2000.0
        df_low_vol.loc[70, "volume"] = 1200.0
        res_low_vol = DistributionIndicator().calculate(df_low_vol)
        assert bool(res_low_vol["dist_s1"].iloc[70]) is False

        # Without prior uptrend (downtrend where MA20 < MA60), S1 must NOT trigger
        downtrend = pd.DataFrame(
            {
                "open": [12.0 - i * 0.03 for i in range(75)],
                "high": [12.2 - i * 0.03 for i in range(75)],
                "low": [11.8 - i * 0.03 for i in range(75)],
                "close": [12.0 - i * 0.03 for i in range(75)],
                "volume": [1000.0] * 75,
            }
        )
        downtrend.loc[70, ["open", "high", "low", "close", "volume"]] = [
            10.5,
            10.6,
            9.7,
            9.8,
            3500.0,
        ]
        res_down = DistributionIndicator().calculate(downtrend)
        assert bool(res_down["dist_s1"].iloc[70]) is False

    def test_s2_lower_secondary_peak_heavy_bear_positive_and_negative(self):
        df = _make_rally_df(95)
        # Left peak at bar 70: new high=16.5 in uptrend
        df.loc[70, ["open", "high", "low", "close", "volume"]] = [16.1, 16.5, 16.0, 16.4, 1100.0]
        # Immediate next-day lower secondary peak at bar 71 (16.1 in [92%, 100%) of 16.5)
        df.loc[71, ["open", "high", "low", "close", "volume"]] = [16.0, 16.1, 15.0, 15.1, 2200.0]

        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s2"].iloc[71]) is True

        # Negative: if bar 71 exceeds left peak (16.6 >= 16.5), S2 must NOT trigger
        df_breakout = df.copy()
        df_breakout.loc[71, "high"] = 16.6
        res_break = DistributionIndicator().calculate(df_breakout)
        assert bool(res_break["dist_s2"].iloc[71]) is False

        # Negative: bar 71 too far below left peak (< 92% of 16.5 = 15.18) -> False
        df_too_low = df.copy()
        df_too_low.loc[71, ["open", "high", "low", "close"]] = [15.0, 15.05, 14.0, 14.1]
        res_low = DistributionIndicator().calculate(df_too_low)
        assert bool(res_low["dist_s2"].iloc[71]) is False

    def test_s3_escalating_volume_decline_after_new_high(self):
        df = _make_rally_df(95)
        # Bar 70 is a new-high peak in uptrend
        df.loc[70, ["open", "high", "low", "close", "volume"]] = [16.1, 16.4, 16.0, 16.3, 1000.0]
        # Bars 71..73: 3 consecutive down days, strict bear candles, escalating volume
        df.loc[71, ["open", "high", "low", "close", "volume"]] = [16.25, 16.3, 15.9, 16.0, 1100.0]
        df.loc[72, ["open", "high", "low", "close", "volume"]] = [15.95, 16.0, 15.5, 15.6, 1300.0]
        df.loc[73, ["open", "high", "low", "close", "volume"]] = [15.55, 15.6, 15.0, 15.1, 1600.0]

        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s3"].iloc[73]) is True

        # Negative: non-escalating volume must NOT trigger S3
        df_flat_vol = df.copy()
        df_flat_vol.loc[73, "volume"] = 1250.0  # < 1300.0 at bar 72
        res_no = DistributionIndicator().calculate(df_flat_vol)
        assert bool(res_no["dist_s3"].iloc[73]) is False

        # Peak at t-4 (one pause bar before 3-day escalating decline) still triggers S3
        df_gap4 = _make_rally_df(95)
        cols = ["open", "high", "low", "close", "volume"]
        df_gap4.loc[70, cols] = [16.1, 16.5, 16.0, 16.4, 900.0]
        df_gap4.loc[71, cols] = [16.2, 16.3, 15.9, 16.0, 1000.0]
        df_gap4.loc[72, cols] = [15.95, 16.0, 15.7, 15.8, 950.0]
        df_gap4.loc[73, cols] = [15.75, 15.8, 15.4, 15.5, 1200.0]
        df_gap4.loc[74, cols] = [15.45, 15.5, 15.0, 15.1, 1600.0]
        res_gap4 = DistributionIndicator().calculate(df_gap4)
        assert bool(res_gap4["dist_s3"].iloc[74]) is True

        # Extended 4-day bear slide with volume surge above prev 2 days also triggers S3
        df_ext = df_gap4.copy()
        df_ext.loc[71, cols] = [16.3, 16.35, 15.9, 16.0, 1350.0]
        df_ext.loc[72, cols] = [15.95, 16.0, 15.7, 15.8, 1100.0]
        df_ext.loc[73, cols] = [15.75, 15.8, 15.4, 15.5, 1250.0]
        df_ext.loc[74, cols] = [15.45, 15.5, 15.0, 15.1, 1600.0]
        res_ext = DistributionIndicator().calculate(df_ext)
        assert bool(res_ext["dist_s3"].iloc[74]) is True

    def test_s4_double_top_with_heavy_bear_at_both_peaks(self):
        df = _make_rally_df(95)
        # Left peak at bar 70 with heavy-volume big bear
        df.loc[70, ["open", "high", "low", "close", "volume"]] = [16.4, 16.5, 15.5, 15.6, 2200.0]
        # Pullback bars 71..75 down to 14.8 (>5% below 16.5)
        for idx, val in [(71, 15.3), (72, 15.0), (73, 14.9), (74, 15.2), (75, 15.7)]:
            df.loc[idx, ["open", "high", "low", "close", "volume"]] = [
                val - 0.05,
                val + 0.1,
                val - 0.1,
                val + 0.05,
                950.0,
            ]
        # Right peak at bar 76 matching 16.5 within 4%, with heavy-volume big bear
        df.loc[76, ["open", "high", "low", "close", "volume"]] = [16.3, 16.45, 15.4, 15.5, 2400.0]

        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s4"].iloc[76]) is True

        # Negative: if left peak had no heavy bear, S4 must NOT trigger
        df_no_left_bear = df.copy()
        df_no_left_bear.loc[70, ["open", "high", "low", "close", "volume"]] = [
            16.1,
            16.5,
            16.0,
            16.4,
            1000.0,
        ]
        res_no = DistributionIndicator().calculate(df_no_left_bear)
        assert bool(res_no["dist_s4"].iloc[76]) is False

    def test_s5_bear_dominates_bull_in_high_wide_range(self):
        df = _make_rally_df(95)
        # Bars 70..79 (10 bars): wide high-level range >= 10% (low=14.4, high=16.5 -> 14.6%)
        # 5 bear bars (body=0.8, vol=2000), 5 bull bars (body=0.2, vol=800)
        for offset in range(10):
            idx = 70 + offset
            if offset % 2 == 0:
                df.loc[idx, ["open", "high", "low", "close", "volume"]] = [
                    16.2,
                    16.5 if offset == 0 else 16.3,
                    15.3,
                    15.4,
                    2000.0,
                ]
            else:
                df.loc[idx, ["open", "high", "low", "close", "volume"]] = [
                    14.5 if offset == 1 else 15.0,
                    15.3,
                    14.4 if offset == 1 else 14.9,
                    14.7 if offset == 1 else 15.2,
                    800.0,
                ]

        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s5"].iloc[79]) is True

        # Strong bear body dominance ("绿长红短") with comparable volume (>= 0.85x) also triggers S5
        df_strong_body = df.copy()
        for offset in range(10):
            idx = 70 + offset
            if offset % 2 == 0:
                df_strong_body.loc[idx, "volume"] = 1000.0
            else:
                df_strong_body.loc[idx, "volume"] = 1100.0  # bear/bull vol = 0.91 >= 0.85
        res_sb = DistributionIndicator().calculate(df_strong_body)
        assert bool(res_sb["dist_s5"].iloc[79]) is True

        # Negative: make bull bars larger in body & volume than bear bars
        df_bull_dom = df.copy()
        for offset in range(10):
            idx = 70 + offset
            if offset % 2 == 0:
                df_bull_dom.loc[idx, ["open", "high", "low", "close", "volume"]] = [
                    15.6,
                    16.5 if offset == 0 else 15.8,
                    15.4,
                    15.5,
                    800.0,
                ]
            else:
                df_bull_dom.loc[idx, ["open", "high", "low", "close", "volume"]] = [
                    14.5 if offset == 1 else 14.9,
                    15.9,
                    14.4 if offset == 1 else 14.8,
                    15.8,
                    2200.0,
                ]
        res_no = DistributionIndicator().calculate(df_bull_dom)
        assert bool(res_no["dist_s5"].iloc[79]) is False

    def test_cooldown_window_duration_and_enable_flags(self):
        df = _apply_s1_bar(_make_rally_df(105), 70, fake_red=False)
        res = DistributionIndicator(cooldown_days=20).calculate(df)

        # Signal at bar 70 -> cooldown active for [70..89] (20 bars), expires at bar 90
        assert bool(res["in_distribution_cooldown"].iloc[69]) is False
        assert res["in_distribution_cooldown"].iloc[70:90].all()
        assert bool(res["in_distribution_cooldown"].iloc[90]) is False

        # Default cooldown_days=30 -> active for [70..99] (30 bars), expires at bar 100
        res_default = DistributionIndicator().calculate(df)
        assert bool(res_default["in_distribution_cooldown"].iloc[69]) is False
        assert res_default["in_distribution_cooldown"].iloc[70:100].all()
        assert bool(res_default["in_distribution_cooldown"].iloc[100]) is False

        # Disabling S1 suppresses the S1 trigger and cooldown
        res_disabled = DistributionIndicator(cooldown_days=20, enable_s1=False).calculate(df)
        assert bool(res_disabled["dist_s1"].iloc[70]) is False
        assert bool(res_disabled["is_distribution_signal"].iloc[70]) is False
        assert bool(res_disabled["in_distribution_cooldown"].iloc[70]) is False

    def test_cooldown_peak_anchored_volume_reclaim(self):
        # Bar 70 reaches wave peak 17.50, bar 72 triggers S2 at lower high 16.90.
        base = _make_rally_df(105)
        cols = ["open", "high", "low", "close", "volume"]
        base.loc[70, cols] = [16.1, 17.50, 16.0, 17.20, 1000.0]
        base.loc[71, cols] = [17.1, 17.15, 16.50, 16.70, 900.0]
        base.loc[72, cols] = [16.85, 16.90, 15.40, 15.50, 2600.0]

        # Case 1: M-top bounce closes > bar 72 high (17.10 > 16.90) but <= wave peak (17.50):
        # must NOT clear cooldown even with heavy volume.
        df_mtop = base.copy()
        df_mtop.loc[75, cols] = [16.50, 17.20, 16.40, 17.10, 2200.0]
        res_mtop = DistributionIndicator().calculate(df_mtop)
        assert bool(res_mtop["dist_s2"].iloc[72]) is True
        assert bool(res_mtop["in_distribution_cooldown"].iloc[75]) is True
        assert bool(res_mtop["in_distribution_cooldown"].iloc[85]) is True

        # Case 2: True breakout above wave peak (> 17.50) with low volume stays in cooldown
        df_low_vol = base.copy()
        df_low_vol.loc[75, cols] = [17.20, 18.00, 17.10, 17.80, 900.0]
        res_low_vol = DistributionIndicator().calculate(df_low_vol)
        assert bool(res_low_vol["in_distribution_cooldown"].iloc[75]) is True

        # Case 3: Fake-red candle above wave peak (close > 17.50, close <= open) holds cooldown
        df_fake_red = base.copy()
        df_fake_red.loc[75, cols] = [18.10, 18.20, 17.55, 17.70, 2200.0]
        res_fake_red = DistributionIndicator().calculate(df_fake_red)
        assert bool(res_fake_red["in_distribution_cooldown"].iloc[75]) is True

        # Case 4: Genuine bull breakout (close > 17.50, close > open, vol >= 1.2x MA20)
        # clears cooldown immediately at bar 75 and remains False afterwards.
        df_reclaim = base.copy()
        df_reclaim.loc[75, cols] = [17.10, 18.00, 17.00, 17.80, 2200.0]
        res_reclaim = DistributionIndicator().calculate(df_reclaim)
        assert bool(res_reclaim["in_distribution_cooldown"].iloc[74]) is True
        assert bool(res_reclaim["in_distribution_cooldown"].iloc[75]) is False
        assert bool(res_reclaim["in_distribution_cooldown"].iloc[76]) is False

        # Case 5: Disabling reclaim keeps full 30-day cooldown even after genuine breakout
        res_no_reclaim = DistributionIndicator(cooldown_reclaim_enabled=False).calculate(df_reclaim)
        assert bool(res_no_reclaim["in_distribution_cooldown"].iloc[75]) is True
        assert bool(res_no_reclaim["in_distribution_cooldown"].iloc[90]) is True

    def test_causality_and_no_nan_or_input_mutation(self):
        df = _apply_s1_bar(_make_rally_df(95), 70, fake_red=False)
        original = df.copy()
        ind = DistributionIndicator()
        res_full = ind.calculate(df)

        pd.testing.assert_frame_equal(df, original)
        for col in ind.get_output_fields():
            assert res_full[col].dtype == bool
            assert not res_full[col].isna().any()

        # Mutate bars after t=72 wildly; outputs at <= 72 must remain identical
        df_mut = df.copy()
        df_mut.loc[73:, ["open", "high", "low", "close", "volume"]] = [
            5.0,
            50.0,
            1.0,
            45.0,
            99999.0,
        ]
        res_mut = ind.calculate(df_mut)
        for col in ind.get_output_fields():
            pd.testing.assert_series_equal(
                res_full[col].iloc[:73], res_mut[col].iloc[:73]
            )

    def test_degenerate_all_bull_all_bear_and_flat_bars(self):
        n = 90
        for mode in ("bull", "bear", "flat"):
            if mode == "bull":
                o = np.full(n, 10.0)
                c = np.full(n, 10.2)
            elif mode == "bear":
                o = np.full(n, 10.2)
                c = np.full(n, 10.0)
            else:
                o = np.full(n, 10.0)
                c = np.full(n, 10.0)
            df = pd.DataFrame(
                {
                    "open": o,
                    "high": np.maximum(o, c),
                    "low": np.minimum(o, c),
                    "close": c,
                    "volume": np.full(n, 1000.0),
                }
            )
            ind = DistributionIndicator()
            res = ind.calculate(df)
            for col in ind.get_output_fields():
                assert res[col].dtype == bool
                assert not res[col].isna().any()

    def test_atr_inflated_abs_bear_and_upper_shadow_branches(self):
        # Prior bars have huge ATR (high-low = 2.0) so a 5.5% bear body (~0.88) has
        # body_atr < 1.2, yet must still qualify via big_bear_abs_pct >= 5%.
        df = _make_rally_df(95)
        for i in range(56, 70):
            mid = (df.loc[i, "open"] + df.loc[i, "close"]) / 2.0
            df.loc[i, ["high", "low"]] = [mid + 1.0, mid - 1.0]
        df.loc[70, ["open", "high", "low", "close", "volume"]] = [17.0, 17.5, 16.0, 16.05, 3500.0]
        res_abs = DistributionIndicator().calculate(df)
        assert bool(res_abs["dist_s1"].iloc[70]) is True

        # Long upper shadow (>= 8% drop from high to close) with >= 2.5% bear body
        # also qualifies when ATR is large.
        df_shadow = df.copy()
        df_shadow.loc[70, ["open", "high", "low", "close", "volume"]] = [
            16.5,
            17.5,
            15.9,
            16.0,
            3500.0,
        ]
        res_shadow = DistributionIndicator().calculate(df_shadow)
        assert bool(res_shadow["dist_s1"].iloc[70]) is True

    def test_heavy_volume_ma5_surge_and_ma60_elevated_branches(self):
        # Inflate MA20 via high volume in bars 50..64 while bars 65..69 settle to 800.
        # Bar 71 at 1500 is < 1.8 * MA20, yet >= 1.6 * MA5(800) and >= 1.2 * MA20?
        # Let's set bars 50..64 volume = 1400, bars 65..69 = 700 -> MA20 = 1225, MA5 = 700.
        # Bar 71 volume = 1500 -> 1.22 * MA20 (< 1.8), 2.14 * MA5 (>= 1.6) -> passes MA5 surge!
        df = _make_rally_df(95)
        df.loc[50:64, "volume"] = 1400.0
        df.loc[65:69, "volume"] = 700.0
        df.loc[70, ["open", "high", "low", "close", "volume"]] = [16.1, 16.5, 16.0, 16.4, 700.0]
        df.loc[71, ["open", "high", "low", "close", "volume"]] = [16.0, 16.1, 15.0, 15.1, 1500.0]
        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s2"].iloc[71]) is True

        # MA60 elevated branch: MA60=1000, MA20=1500 (bars 51..70=1500), bar 71=1850
        # -> 1.23 * MA20 (< 1.8), 1.23 * MA5 (< 1.6), 1.85 * MA60 (>= 1.8) & vol > prev_vol
        df60 = _make_rally_df(95)
        df60.loc[10:50, "volume"] = 800.0
        df60.loc[51:70, "volume"] = 1500.0
        df60.loc[70, ["open", "high", "low", "close", "volume"]] = [16.1, 16.5, 16.0, 16.4, 1500.0]
        df60.loc[71, ["open", "high", "low", "close", "volume"]] = [16.0, 16.1, 15.0, 15.1, 1900.0]
        res60 = DistributionIndicator().calculate(df60)
        assert bool(res60["dist_s2"].iloc[71]) is True

    def test_suspended_bars_do_not_wipe_out_volume_baselines(self):
        df = _apply_s1_bar(_make_rally_df(95), 70, fake_red=False)
        # Insert 2 suspended bars (volume=NaN) shortly before bar 70
        df.loc[67:68, "volume"] = float("nan")
        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s1"].iloc[70]) is True

    def test_s3_sustained_high_volume_step_down_positive_and_negative(self):
        df = _make_rally_df(95)
        cols = ["open", "high", "low", "close", "volume"]
        df.loc[70, cols] = [16.1, 16.5, 16.0, 16.4, 1000.0]
        # Non-escalating bear bars with >= 6% drop and sustained >= 1.3x MA60 & >= 0.95x bull vol
        df.loc[71, cols] = [16.3, 16.35, 15.85, 15.9, 1450.0]
        df.loc[72, cols] = [15.85, 15.9, 15.45, 15.5, 1400.0]
        df.loc[73, cols] = [15.45, 15.5, 15.0, 15.1, 1380.0]

        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s3"].iloc[73]) is True

        # Negative: when recent bull candles had much higher volume (like 301101.SZ),
        # shrinking bear volume (< 0.95x bull vol) must NOT trigger S3 even if > 1.3x MA60.
        df_shrinking = df.copy()
        df_shrinking.loc[66:70, "volume"] = 1800.0
        res_no = DistributionIndicator().calculate(df_shrinking)
        assert bool(res_no["dist_s3"].iloc[73]) is False

    def test_gap_down_real_bear_triggers_big_bear_when_body_under_five_pct(self):
        df = _make_rally_df(95)
        # Inflate ATR on bars 56..69 so atr_bear_ok is False; at bar 71 body=3.5% (< 5%
        # abs_bear_ok) yet gap-down makes close drop vs bar 70 = 5.9% (>= 5%) -> S2 fires.
        for i in range(56, 70):
            mid = (df.loc[i, "open"] + df.loc[i, "close"]) / 2.0
            df.loc[i, ["high", "low"]] = [mid + 1.2, mid - 1.2]
        df.loc[70, ["open", "high", "low", "close", "volume"]] = [
            16.2,
            17.1,
            16.1,
            16.9,
            1000.0,
        ]
        o = 16.9 * 0.975
        c = o * 0.965  # intraday body = 3.5%, close drop vs bar 70 = -5.91%
        df.loc[71, ["open", "high", "low", "close", "volume"]] = [
            o,
            o + 0.05,
            c - 0.05,
            c,
            3500.0,
        ]
        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s2"].iloc[71]) is True

    def test_s4_left_peak_heavy_bear_within_two_bars_after_peak(self):
        df = _make_rally_df(95)
        cols = ["open", "high", "low", "close", "volume"]
        # Bar 70 is peak (bull candle), bar 71 pauses, bar 72 (left_idx + 2) slams heavy bear
        df.loc[70, cols] = [16.1, 16.6, 16.0, 16.5, 1100.0]
        df.loc[71, cols] = [16.4, 16.5, 16.1, 16.3, 950.0]
        df.loc[72, cols] = [16.2, 16.25, 15.2, 15.3, 2200.0]
        for idx, val in [(73, 15.0), (74, 14.9), (75, 15.2), (76, 15.7)]:
            df.loc[idx, cols] = [val - 0.05, val + 0.1, val - 0.1, val + 0.05, 900.0]
        df.loc[77, cols] = [16.35, 16.45, 15.4, 15.5, 2400.0]

        res = DistributionIndicator().calculate(df)
        assert bool(res["dist_s4"].iloc[77]) is True
