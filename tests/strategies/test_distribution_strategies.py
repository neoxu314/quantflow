"""Tests for DailyBullishOversoldMacdAtrCnBuy and MainForceDistributionCnSell."""

from unittest.mock import patch

import pandas as pd

from quantflow.backtest.rebound import evaluate
from quantflow.data import StockCode
from quantflow.indicators.custom import DualLineIndicator
from quantflow.indicators.factory import IndicatorFactory
from quantflow.indicators.standard import KDJIndicator
from quantflow.strategies.buy import (
    DailyBullishOversoldMacdAtrBuy,
    DailyBullishOversoldMacdAtrCnBuy,
)
from quantflow.strategies.sell import MainForceDistributionCnSell
from tests.support.replay_market import bars as market_bars


def _make_cn_test_df(n: int = 110) -> pd.DataFrame:
    """Build a synthetic frame with an uptrend peak at bar 69 and calm post-bar-70 recovery."""
    df = pd.DataFrame(
        {
            "open": [16.9] * n,
            "high": [17.1] * n,
            "low": [16.8] * n,
            "close": [17.0] * n,
            "volume": [800.0] * n,
            "short_trend_line": [15.0 if i < 20 else 17.8 + (i - 20) * 0.01 for i in range(n)],
            "long_short_line": [15.8 + i * 0.01 for i in range(n)],
            "J": [10.0] * n,
            "MACD": [0.0] * n,
            "macd_prev_atr": [2.0] * n,
            "macd_atr_threshold": [-1.0] * n,
            "is_macd_atr_oversold": [False] * n,
        }
    )
    for i in range(70):
        base = 10.0 + i * 0.08 if i < 55 else 14.4 + (i - 54) * 0.30
        df.loc[i, ["open", "high", "low", "close", "volume"]] = [
            base - 0.05,
            base + 0.15,
            base - 0.15,
            base + 0.05,
            1000.0,
        ]
    prev_c = df.loc[69, "close"]
    df.loc[70, ["open", "high", "low", "close", "volume"]] = [
        prev_c * 1.01,
        prev_c * 1.03,
        prev_c * 0.93,
        prev_c * 0.94,
        3500.0,
    ]
    return df


class TestDailyBullishOversoldMacdAtrCnBuy:
    def test_metadata_and_required_indicators(self):
        IndicatorFactory._config = None
        IndicatorFactory._class_map.clear()
        strat = DailyBullishOversoldMacdAtrCnBuy()
        assert strat.name == "DailyBullishOversoldMacdAtrCN"
        assert strat.signal_type == "buy"
        assert "仅限A股" in (strat.__doc__ or "")
        req_names = [ind.name for ind in strat.get_required_indicators()]
        assert req_names == ["DualLine", "KDJ", "MACD", "MACDATR", "DualLineTrend", "Distribution"]

    def test_blocks_entry_during_distribution_cooldown_and_recovers_after(self):
        df = _make_cn_test_df(110)
        # Signal at bar 70 blocks [70..99] under default cooldown_days=30; expires at bar 100
        for idx in (75, 100):
            df.loc[idx, "MACD"] = -1.5
            df.loc[idx, "is_macd_atr_oversold"] = True

        unshielded = DailyBullishOversoldMacdAtrBuy().generate_signals(df)
        shielded = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)

        # Without shield, both bar 75 and bar 100 trigger
        assert bool(unshielded["buy_signal"].iloc[75]) is True
        assert bool(unshielded["buy_signal"].iloc[100]) is True

        # With shield (cooldown=30 -> [70..99]), bar 75 is blocked, bar 100 passes
        assert bool(shielded["buy_signal"].iloc[75]) is False
        assert shielded["signal_reason"].iloc[75] == ""
        assert bool(shielded["buy_signal"].iloc[100]) is True
        assert "[A股]" in shielded["signal_reason"].iloc[100]
        assert "no distribution cooldown" in shielded["signal_reason"].iloc[100]

    def test_peak_anchored_reclaim_unblocks_strategy_entry_while_mtop_stays_blocked(self):
        # Bar 70 has wave peak high = prev_c * 1.03 (~19.50); S1 triggers at bar 70.
        df_mtop = _make_cn_test_df(110)
        wave_peak = float(df_mtop.loc[70, "high"])
        df_mtop.loc[75, ["open", "high", "low", "close", "volume"]] = [
            wave_peak * 0.94,
            wave_peak * 0.98,
            wave_peak * 0.93,
            wave_peak * 0.97,
            3000.0,
        ]
        df_mtop.loc[80, "MACD"] = -1.5
        df_mtop.loc[80, "is_macd_atr_oversold"] = True
        res_mtop = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df_mtop)
        assert bool(res_mtop["buy_signal"].iloc[80]) is False

        # Genuine volume breakout (close > wave_peak, bull candle, heavy vol) at bar 75
        # clears cooldown so bar 80 can trigger entry.
        df_reclaim = df_mtop.copy()
        df_reclaim.loc[75, ["open", "high", "low", "close", "volume"]] = [
            wave_peak * 0.98,
            wave_peak * 1.05,
            wave_peak * 0.97,
            wave_peak * 1.04,
            3000.0,
        ]
        res_reclaim = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df_reclaim)
        assert bool(res_reclaim["in_distribution_cooldown"].iloc[75]) is False
        assert bool(res_reclaim["buy_signal"].iloc[80]) is True

    def test_yaml_override_cooldown_days_changes_shield_window(self):
        df = _make_cn_test_df(105)
        df.loc[78, "MACD"] = -1.5
        df.loc[78, "is_macd_atr_oversold"] = True

        base_cfg = {
            "DualLine": {"enabled": True, "params": {}},
            "KDJ": {"enabled": True, "params": {}},
            "MACD": {"enabled": True, "params": {}},
            "MACDATR": {"enabled": True, "params": {}},
            "DualLineTrend": {"enabled": True, "params": {}},
            "Distribution": {"enabled": True, "params": {"cooldown_days": 5}},
        }
        with patch.object(IndicatorFactory, "_load_config", return_value=base_cfg):
            res_short = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)
        assert bool(res_short["buy_signal"].iloc[78]) is True

        long_cfg = {
            **base_cfg,
            "Distribution": {"enabled": True, "params": {"cooldown_days": 15}},
        }
        with patch.object(IndicatorFactory, "_load_config", return_value=long_cfg):
            res_long = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)
        assert bool(res_long["buy_signal"].iloc[78]) is False

    def test_warmup_and_nan_yield_strict_bool_false(self):
        dates = pd.date_range("2024-01-01", periods=50, freq="D")
        close = [100.0] * 50
        df = pd.DataFrame(
            {
                "date": dates,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": [0] * 50,
            }
        ).set_index("date")
        df = KDJIndicator().calculate(df)
        df = DualLineIndicator().calculate(df)

        res = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)
        assert res["buy_signal"].dtype == bool
        assert not res["buy_signal"].isna().any()
        assert bool(res["buy_signal"].iloc[-1]) is False

    def test_rebound_backtest_supports_daily_bull_oversold_macd_atr_cn(self):
        data = market_bars(StockCode("AAPL", "US"))
        periods = {"complete": ("2025-06-03", "2025-07-01")}
        result = evaluate(data, periods, strategy_id="daily_bull_oversold_macd_atr_cn")
        assert result["strategy"] == "daily_bull_oversold_macd_atr_cn"
        assert "Distribution" in result["indicator_params"]


class TestMainForceDistributionCnSell:
    def test_metadata_and_sell_signal_reason(self):
        IndicatorFactory._config = None
        IndicatorFactory._class_map.clear()
        strat = MainForceDistributionCnSell()
        assert strat.name == "MainForceDistributionCN"
        assert strat.signal_type == "sell"
        assert "仅限A股" in (strat.__doc__ or "")
        assert [ind.name for ind in strat.get_required_indicators()] == ["Distribution"]

        df = pd.DataFrame(
            {
                "open": [10.0] * 5,
                "high": [10.2] * 5,
                "low": [9.8] * 5,
                "close": [10.1] * 5,
                "volume": [1000.0] * 5,
                "dist_s1": [False, True, False, False, True],
                "dist_s2": [False, False, False, False, False],
                "dist_s3": [False, False, False, False, False],
                "dist_s4": [False, False, False, False, False],
                "dist_s5": [False, False, False, False, True],
                "is_distribution_signal": [False, True, False, False, True],
            }
        )

        res = strat.generate_signals(df)
        assert res["sell_signal"].tolist() == [False, True, False, False, True]
        assert res["signal_reason"].iloc[0] == ""
        assert res["signal_reason"].iloc[1] == "[A股] Main-force distribution: S1"
        assert res["signal_reason"].iloc[4] == "[A股] Main-force distribution: S1, S5"
