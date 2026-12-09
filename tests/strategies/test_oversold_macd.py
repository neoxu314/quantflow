"""Tests for DailyBullishOversoldMacdBuy strategy."""

from unittest.mock import patch

import pandas as pd

from quantflow.backtest.rebound import evaluate
from quantflow.data import StockCode
from quantflow.indicators.custom import DualLineIndicator
from quantflow.indicators.factory import IndicatorFactory
from quantflow.indicators.standard import KDJIndicator
from quantflow.strategies.buy import (
    DailyBullishOversoldBuy,
    DailyBullishOversoldMacdBuy,
)
from tests.support.replay_market import bars as market_bars


def _precomputed_frame(macd_values, *, j_val=10.0, close=45.0, short_line=50.0, long_line=40.0):
    n = len(macd_values)
    return pd.DataFrame(
        {
            "close": [close] * n,
            "high": [close + 1.0] * n,
            "low": [close - 1.0] * n,
            "short_trend_line": [short_line] * n,
            "long_short_line": [long_line] * n,
            "J": [j_val] * n,
            "MACD": macd_values,
        }
    )


class TestDailyBullishOversoldMacdBuy:
    def test_metadata_and_required_indicators(self):
        IndicatorFactory._config = None
        IndicatorFactory._class_map.clear()
        strat = DailyBullishOversoldMacdBuy()
        assert strat.name == "DailyBullishOversoldMacd"
        assert strat.signal_type == "buy"
        req_names = [ind.name for ind in strat.get_required_indicators()]
        assert req_names == ["DualLine", "KDJ", "MACD", "MACDDepth"]
        assert req_names.index("MACD") < req_names.index("MACDDepth")
        assert strat.get_lookback_bars() == max(
            ind.lookback_bars for ind in strat.get_required_indicators()
        )

    def test_filters_shallow_macd_while_keeping_base_strategy_unchanged(self):
        # Day 10 (window [0..9]): prior max abs = 2.0, m=0.5 -> threshold = -1.0; -0.5 fails
        # Day 11 (window [1..10]): prior max abs = 2.0, m=0.5 -> threshold = -1.0; -1.5 passes
        macd = [0.1, 2.0] + [0.1] * 8 + [-0.5, -1.5]
        df = _precomputed_frame(macd)

        base = DailyBullishOversoldBuy().generate_signals(df)
        filtered = DailyBullishOversoldMacdBuy().generate_signals(df)

        assert bool(base["buy_signal"].iloc[10]) is True
        assert bool(base["buy_signal"].iloc[11]) is True

        assert bool(filtered["buy_signal"].iloc[10]) is False
        assert bool(filtered["buy_signal"].iloc[11]) is True
        assert "MACD=-1.5000 < -1.0000" in filtered["signal_reason"].iloc[11]
        assert filtered["signal_reason"].iloc[10] == ""

    def test_requires_all_four_conditions(self):
        macd = [2.0] + [0.1] * 9 + [-1.5]

        # Break bull trend
        res_bear = DailyBullishOversoldMacdBuy().generate_signals(
            _precomputed_frame(macd, short_line=35.0, long_line=40.0, close=45.0)
        )
        assert bool(res_bear["buy_signal"].iloc[10]) is False

        # Break KDJ oversold
        res_not_oversold = DailyBullishOversoldMacdBuy().generate_signals(
            _precomputed_frame(macd, j_val=25.0)
        )
        assert bool(res_not_oversold["buy_signal"].iloc[10]) is False

        # Break support
        res_broken = DailyBullishOversoldMacdBuy().generate_signals(
            _precomputed_frame(macd, close=39.0, long_line=40.0)
        )
        assert bool(res_broken["buy_signal"].iloc[10]) is False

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

        res = DailyBullishOversoldMacdBuy().generate_signals(df)
        assert res["buy_signal"].dtype == bool
        assert not res["buy_signal"].isna().any()
        assert bool(res["buy_signal"].iloc[-1]) is False

    def test_config_override_changes_threshold_selectivity(self):
        # Prior max abs = 2.0, today = -1.2 -> passes m=0.5 (-1.0), fails m=0.7 (-1.4)
        df = _precomputed_frame([2.0] + [0.1] * 9 + [-1.2])

        cfg_loose = {
            "DualLine": {"enabled": True, "params": {}},
            "KDJ": {"enabled": True, "params": {}},
            "MACD": {"enabled": True, "params": {}},
            "MACDDepth": {"enabled": True, "params": {"lookback_days": 10, "threshold_m": 0.5}},
        }
        with patch.object(IndicatorFactory, "_load_config", return_value=cfg_loose):
            res_loose = DailyBullishOversoldMacdBuy().generate_signals(df)
        assert bool(res_loose["buy_signal"].iloc[10]) is True

        cfg_strict = {
            **cfg_loose,
            "MACDDepth": {"enabled": True, "params": {"lookback_days": 10, "threshold_m": 0.7}},
        }
        with patch.object(IndicatorFactory, "_load_config", return_value=cfg_strict):
            res_strict = DailyBullishOversoldMacdBuy().generate_signals(df)
        assert bool(res_strict["buy_signal"].iloc[10]) is False

    def test_rebound_backtest_supports_daily_bull_oversold_macd(self):
        data = market_bars(StockCode("AAPL", "US"))
        periods = {"complete": ("2025-06-03", "2025-07-01")}
        base = evaluate(data, periods, strategy_id="daily_bull_oversold")
        filtered = evaluate(data, periods, strategy_id="daily_bull_oversold_macd")

        assert base["strategy"] == "daily_bull_oversold"
        assert filtered["strategy"] == "daily_bull_oversold_macd"
        assert "MACDDepth" in filtered["indicator_params"]
        assert filtered["indicator_params"]["MACDDepth"] == {
            "lookback_days": 10,
            "threshold_m": 0.5,
        }
        base_first = next(
            r for r in base["results"] if (r["scenario"], r["horizon"]) == ("first_oversold", 5)
        )
        filt_first = next(
            r for r in filtered["results"] if (r["scenario"], r["horizon"]) == ("first_oversold", 5)
        )
        assert filt_first["signals"] <= base_first["signals"]
