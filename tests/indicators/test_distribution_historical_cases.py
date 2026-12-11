"""Offline regression tests for Distribution S1~S5 across 16 historical + 3 live cases."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from quantflow.indicators.custom import DistributionIndicator
from quantflow.indicators.factory import IndicatorFactory
from quantflow.strategies.buy import (
    DailyBullishOversoldMacdAtrBuy,
    DailyBullishOversoldMacdAtrCnBuy,
)
from quantflow.strategies.sell import MainForceDistributionCnSell

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "distribution_cases"
MANIFEST_PATH = FIXTURE_DIR / "cases.json"


def _load_manifest() -> list[dict]:
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return list(data["cases"])


_CASES = _load_manifest()
_HISTORICAL_CASES = [c for c in _CASES if c["kind"] == "historical"]
_CASE_BY_ID = {c["id"]: c for c in _CASES}


def _load_case_df(case: dict) -> pd.DataFrame:
    df = pd.read_csv(FIXTURE_DIR / case["file"])
    df = df.sort_values("date").reset_index(drop=True)
    return df


class TestDistributionCaseFixtures:
    def test_manifest_contains_16_historical_and_3_live_cases(self):
        assert len(_CASES) == 19
        assert len(_HISTORICAL_CASES) == 16
        assert sum(1 for c in _CASES if c["kind"] == "live") == 3

        for case in _CASES:
            df = _load_case_df(case)
            assert list(df.columns) == ["date", "open", "high", "low", "close", "volume"]
            assert len(df) >= 140
            assert not df[["open", "high", "low", "close", "volume"]].isna().any().any()
            assert (df["volume"] > 0).all()
            assert df["date"].is_monotonic_increasing

    @pytest.mark.parametrize("case", _HISTORICAL_CASES, ids=[c["id"] for c in _HISTORICAL_CASES])
    def test_historical_cases_trigger_expected_indicator_and_sell_strategy(self, case: dict):
        IndicatorFactory._config = None
        df = _load_case_df(case)
        w_start, w_end = case["signal_window"]

        dist_df = DistributionIndicator().calculate(df)
        sell_df = MainForceDistributionCnSell().generate_signals(df)

        win_mask = (dist_df["date"] >= w_start) & (dist_df["date"] <= w_end)
        win_dist = dist_df.loc[win_mask]
        win_sell = sell_df.loc[win_mask]

        hits = win_dist.loc[win_dist["is_distribution_signal"]]
        assert not hits.empty, f"{case['id']} produced no signals in {w_start}..{w_end}"
        assert bool(hits["in_distribution_cooldown"].all()) is True

        # Every expected S1..S5 pattern must appear inside the case window
        observed_patterns = set()
        for pat in ("S1", "S2", "S3", "S4", "S5"):
            col = f"dist_{pat.lower()}"
            if bool(win_dist[col].any()):
                observed_patterns.add(pat)
        assert set(case["expected_patterns"]).issubset(observed_patterns), (
            f"{case['id']} expected {case['expected_patterns']}, got {sorted(observed_patterns)}"
        )

        # Sell strategy must fire on the exact same bars with matching reason tags & diagnostics
        pd.testing.assert_series_equal(
            win_sell["sell_signal"],
            win_dist["is_distribution_signal"],
            check_names=False,
        )
        combined_reasons = " ".join(
            win_sell.loc[win_sell["sell_signal"], "signal_reason"].astype(str).tolist()
        )
        for pat in case["expected_patterns"]:
            assert pat in combined_reasons

        first_hit_pos = int(hits.index[0])
        steps = MainForceDistributionCnSell().get_diagnostic_steps(df.iloc[: first_hit_pos + 1])
        assert len(steps) == 1
        assert steps[0]["id"] == "is_distribution_signal"
        assert steps[0]["passed"] is True

    @pytest.mark.parametrize("case", _CASES, ids=[c["id"] for c in _CASES])
    def test_buy_strategy_never_fires_during_distribution_cooldown(self, case: dict):
        IndicatorFactory._config = None
        df = _load_case_df(case)
        res = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)
        assert not (res["buy_signal"] & res["in_distribution_cooldown"]).any()

    def test_live_688018_lexin_s2_s3_and_cooldown_shield(self):
        IndicatorFactory._config = None
        df = _load_case_df(_CASE_BY_ID["17_live_688018_sh_2026"])

        res = DistributionIndicator().calculate(df)
        by_date = res.set_index("date")
        assert bool(by_date.loc["2026-11-12", "dist_s2"]) is True
        assert bool(by_date.loc["2026-11-16", "dist_s3"]) is True
        assert bool(by_date.loc["2026-12-10", "in_distribution_cooldown"]) is True

        # Even if S3 is disabled, the 30-day peak-anchored cooldown from 2026-11-12 S2
        # keeps 2026-12-10 shielded, and the 2026-11-30 lower M-top bounce does NOT clear it.
        res_no_s3 = DistributionIndicator(enable_s3=False).calculate(df)
        by_date_ns3 = res_no_s3.set_index("date")
        assert bool(by_date_ns3.loc["2026-11-30", "in_distribution_cooldown"]) is True
        assert bool(by_date_ns3.loc["2026-12-10", "in_distribution_cooldown"]) is True

        with IndicatorFactory.override({"MACDATR": {"threshold_k": 0.2}}):
            unshielded = DailyBullishOversoldMacdAtrBuy().generate_signals(df)
            shielded = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)
            steps = DailyBullishOversoldMacdAtrCnBuy().get_diagnostic_steps(df)

        assert bool(unshielded["buy_signal"].iloc[-1]) is True
        assert bool(shielded["buy_signal"].iloc[-1]) is False
        cooldown_step = next(s for s in steps if s["id"] == "not_in_cooldown")
        assert cooldown_step["passed"] is False

    def test_live_603236_quectel_s3_and_cooldown_shield(self):
        IndicatorFactory._config = None
        df = _load_case_df(_CASE_BY_ID["18_live_603236_sh_2026"])

        res = DistributionIndicator().calculate(df)
        by_date = res.set_index("date")
        assert bool(by_date.loc["2026-12-04", "dist_s3"]) is True
        assert bool(by_date.loc["2026-12-10", "in_distribution_cooldown"]) is True

        shielded = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)
        steps = DailyBullishOversoldMacdAtrCnBuy().get_diagnostic_steps(df)
        assert bool(shielded["buy_signal"].iloc[-1]) is False
        cooldown_step = next(s for s in steps if s["id"] == "not_in_cooldown")
        assert cooldown_step["passed"] is False

    def test_live_301101_mingyue_negative_s3_and_peak_reclaim_unblock(self):
        IndicatorFactory._config = None
        case = _CASE_BY_ID["19_live_neg_301101_sz_2026"]
        df = _load_case_df(case)
        w_start, w_end = case["signal_window"]

        res = DistributionIndicator().calculate(df)
        win = res.loc[(res["date"] >= w_start) & (res["date"] <= w_end)]
        assert not win["is_distribution_signal"].any()

        # Prior 2026-10-29 distribution signal is cleared by the 2026-11-05 peak breakout
        by_date = res.set_index("date")
        assert bool(by_date.loc["2026-10-29", "is_distribution_signal"]) is True
        assert bool(by_date.loc["2026-11-05", "in_distribution_cooldown"]) is False
        assert bool(by_date.loc["2026-12-10", "in_distribution_cooldown"]) is False

        with IndicatorFactory.override({"MACDATR": {"threshold_k": 0.3}}):
            unshielded = DailyBullishOversoldMacdAtrBuy().generate_signals(df)
            shielded = DailyBullishOversoldMacdAtrCnBuy().generate_signals(df)
            steps = DailyBullishOversoldMacdAtrCnBuy().get_diagnostic_steps(df)

        assert bool(unshielded["buy_signal"].iloc[-1]) is True
        assert bool(shielded["buy_signal"].iloc[-1]) is True
        cooldown_step = next(s for s in steps if s["id"] == "not_in_cooldown")
        assert cooldown_step["passed"] is True
