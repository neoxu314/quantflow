"""Tests for DailyBullishOversoldMacdAtrBuy strategy."""

from unittest.mock import patch

import pandas as pd

from quantflow.backtest.rebound import evaluate
from quantflow.data import StockCode
from quantflow.indicators.custom import DualLineIndicator
from quantflow.indicators.factory import IndicatorFactory
from quantflow.indicators.standard import KDJIndicator
from quantflow.strategies.buy import (
    DailyBullishOversoldBuy,
    DailyBullishOversoldMacdAtrBuy,
)
from tests.support.replay_market import bars as market_bars


def _precomputed_frame(
    macd_values,
    *,
    j_val=10.0,
    close=45.0,
    high=46.0,
    low=44.0,
    short_line=50.0,
    long_line=40.0,
    short_step=0.1,
    long_step=0.1,
):
    n = len(macd_values)
    return pd.DataFrame(
        {
            "close": [close] * n,
            "high": [high] * n,
            "low": [low] * n,
            "short_trend_line": [short_line + i * short_step for i in range(n)],
            "long_short_line": [long_line + i * long_step for i in range(n)],
            "J": [j_val] * n,
            "MACD": macd_values,
        }
    )


class TestDailyBullishOversoldMacdAtrBuy:
    def test_metadata_and_required_indicators(self):
        IndicatorFactory._config = None
        IndicatorFactory._class_map.clear()
        strat = DailyBullishOversoldMacdAtrBuy()
        assert strat.name == "DailyBullishOversoldMacdAtr"
        assert strat.signal_type == "buy"
        req_names = [ind.name for ind in strat.get_required_indicators()]
        assert req_names == ["DualLine", "KDJ", "MACD", "MACDATR", "DualLineTrend"]
        assert req_names.index("MACD") < req_names.index("MACDATR")
        assert strat.get_lookback_bars() == max(
            ind.lookback_bars for ind in strat.get_required_indicators()
        )

    def test_filters_shallow_macd_relative_to_atr_while_keeping_base_unchanged(self):
        # high=46, low=44, close=45 -> TR=2.0 -> prev_atr=2.0 on bars >= 14.
        # With default k=0.5, threshold = -1.0.
        # Bar 14: MACD = -0.5 (NOT deep); Bar 15: MACD = -1.5 (DEEP, MACD/ATR = -0.75)
        macd = [0.0] * 14 + [-0.5, -1.5]
        df = _precomputed_frame(macd)

        base = DailyBullishOversoldBuy().generate_signals(df)
        filtered = DailyBullishOversoldMacdAtrBuy().generate_signals(df)

        assert bool(base["buy_signal"].iloc[14]) is True
        assert bool(base["buy_signal"].iloc[15]) is True

        assert bool(filtered["buy_signal"].iloc[14]) is False
        assert bool(filtered["buy_signal"].iloc[15]) is True
        assert "MACD=-1.5000 < -1.0000" in filtered["signal_reason"].iloc[15]
        assert "MACD/ATR=-0.75" in filtered["signal_reason"].iloc[15]
        assert "LSlope=+0.05" in filtered["signal_reason"].iloc[15]
        assert filtered["signal_reason"].iloc[14] == ""

    def test_requires_all_conditions_including_option_b_trend_quality(self):
        macd = [0.0] * 14 + [-1.5]

        res_bear = DailyBullishOversoldMacdAtrBuy().generate_signals(
            _precomputed_frame(macd, short_line=35.0, long_line=40.0, close=45.0)
        )
        assert bool(res_bear["buy_signal"].iloc[14]) is False

        res_not_oversold = DailyBullishOversoldMacdAtrBuy().generate_signals(
            _precomputed_frame(macd, j_val=25.0)
        )
        assert bool(res_not_oversold["buy_signal"].iloc[14]) is False

        res_broken = DailyBullishOversoldMacdAtrBuy().generate_signals(
            _precomputed_frame(macd, close=39.0, high=40.0, low=38.0, long_line=40.0)
        )
        assert bool(res_broken["buy_signal"].iloc[14]) is False

        # Flat long_short_line violates Option B minimum upward slope floor
        res_flat_long = DailyBullishOversoldMacdAtrBuy().generate_signals(
            _precomputed_frame(macd, long_step=0.0, short_step=0.1)
        )
        assert bool(res_flat_long["buy_signal"].iloc[14]) is False

        # Mild short pullback (-0.08/bar -> slope -0.04 >= -0.15) is allowed by Option B
        res_mild_dip = DailyBullishOversoldMacdAtrBuy().generate_signals(
            _precomputed_frame(macd, short_step=-0.08, long_step=0.1)
        )
        assert bool(res_mild_dip["buy_signal"].iloc[14]) is True

        # Steep short dive (-0.5/bar -> slope -0.25 < -0.15) is rejected by Option B
        res_steep_dip = DailyBullishOversoldMacdAtrBuy().generate_signals(
            _precomputed_frame(macd, short_step=-0.50, long_step=0.1)
        )
        assert bool(res_steep_dip["buy_signal"].iloc[14]) is False

        # Near-dead-cross compressed channel (< 0.2 * ATR) is rejected
        res_narrow = DailyBullishOversoldMacdAtrBuy().generate_signals(
            _precomputed_frame(macd, short_line=40.2, long_line=40.0)
        )
        assert bool(res_narrow["buy_signal"].iloc[14]) is False

    def test_warmup_and_nan_yield_strict_bool_false(self):
        dates = pd.date_range("2024-01-01", periods=50, freq="D")
        close = [100.0] * 50
        df = pd.DataFrame(
            {
                "date": dates,
                "high": close,
                "low": close,
                "close": close,
                "volume": [0] * 50,
            }
        ).set_index("date")
        df = KDJIndicator().calculate(df)
        df = DualLineIndicator().calculate(df)

        res = DailyBullishOversoldMacdAtrBuy().generate_signals(df)
        assert res["buy_signal"].dtype == bool
        assert not res["buy_signal"].isna().any()
        assert bool(res["buy_signal"].iloc[-1]) is False

    def test_config_override_changes_threshold_selectivity(self):
        # prev_atr = 2.0, today MACD = -1.2 -> passes k=0.5 (-1.0), fails k=0.8 (-1.6)
        df = _precomputed_frame([0.0] * 14 + [-1.2])

        cfg_loose = {
            "DualLine": {"enabled": True, "params": {}},
            "KDJ": {"enabled": True, "params": {}},
            "MACD": {"enabled": True, "params": {}},
            "MACDATR": {"enabled": True, "params": {"atr_period": 14, "threshold_k": 0.5}},
            "DualLineTrend": {"enabled": True, "params": {}},
        }
        with patch.object(IndicatorFactory, "_load_config", return_value=cfg_loose):
            res_loose = DailyBullishOversoldMacdAtrBuy().generate_signals(df)
        assert bool(res_loose["buy_signal"].iloc[14]) is True

        cfg_strict = {
            **cfg_loose,
            "MACDATR": {"enabled": True, "params": {"atr_period": 14, "threshold_k": 0.8}},
        }
        with patch.object(IndicatorFactory, "_load_config", return_value=cfg_strict):
            res_strict = DailyBullishOversoldMacdAtrBuy().generate_signals(df)
        assert bool(res_strict["buy_signal"].iloc[14]) is False

        # DualLineTrend min_short_slope_atr=0.0 switches to strict Option A rejection
        mild_df = _precomputed_frame([0.0] * 14 + [-1.2], short_step=-0.08, long_step=0.1)
        cfg_option_a = {
            **cfg_loose,
            "DualLineTrend": {"enabled": True, "params": {"min_short_slope_atr": 0.0}},
        }
        with patch.object(IndicatorFactory, "_load_config", return_value=cfg_option_a):
            res_opt_a = DailyBullishOversoldMacdAtrBuy().generate_signals(mild_df)
        assert bool(res_opt_a["buy_signal"].iloc[14]) is False

    def test_rebound_backtest_supports_daily_bull_oversold_macd_atr(self):
        data = market_bars(StockCode("AAPL", "US"))
        periods = {"complete": ("2025-06-03", "2025-07-01")}
        base = evaluate(data, periods, strategy_id="daily_bull_oversold")
        filtered = evaluate(data, periods, strategy_id="daily_bull_oversold_macd_atr")

        assert filtered["strategy"] == "daily_bull_oversold_macd_atr"
        assert "MACDATR" in filtered["indicator_params"]
        assert filtered["indicator_params"]["MACDATR"] == {
            "atr_period": 14,
            "threshold_k": 0.5,
        }
        base_first = next(
            r for r in base["results"] if (r["scenario"], r["horizon"]) == ("first_oversold", 5)
        )
        filt_first = next(
            r for r in filtered["results"] if (r["scenario"], r["horizon"]) == ("first_oversold", 5)
        )
        assert filt_first["signals"] <= base_first["signals"]
