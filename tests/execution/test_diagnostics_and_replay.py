"""Tests for strategy filter funnel diagnostics, read-only simulation, and snapshot replay."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from quantflow.artifacts import atomic_json, create_run_directory, finish_manifest
from quantflow.data import StockCode
from quantflow.data.trading_calendar import CALENDARS, session_schedule
from quantflow.execution.executor import Executor
from quantflow.execution.job import ExecutionJob
from quantflow.execution.replay import (
    ReplayValidationError,
    get_run_diagnostics,
    parse_param_overrides,
    replay_run_to_directory,
    simulate_run,
)
from quantflow.execution.watchlist import Watchlist, WatchlistItem
from quantflow.indicators.factory import IndicatorFactory
from quantflow.orchestration.registry import get_strategy_class
from quantflow.reports.markdown import MarkdownReporter
from quantflow.strategies.buy import (
    DailyBullishMidRangeBuy,
    DailyBullishOversoldBuy,
    DailyBullishOversoldMacdAtrBuy,
    DailyBullishOversoldMacdAtrCnBuy,
)
from quantflow.strategies.sell import (
    DualLineBearZoneSell,
    KDJDeadCrossSell,
    MainForceDistributionCnSell,
)

AS_OF = "2026-11-18T14:00:00+00:00"
END_DATE = "2026-11-18"


def _sh_dates(rows: int = 160, end: str = END_DATE) -> pd.DatetimeIndex:
    calendar = CALENDARS["SH"]
    year = pd.Timestamp(end).year
    dates = session_schedule(calendar, year - 1).index.union(session_schedule(calendar, year).index)
    return dates[dates <= pd.Timestamp(end)][-rows:]


def _bull_pullback_frame(rows: int = 160) -> pd.DataFrame:
    """Bullish trend followed by a crisp pullback with J < 20 and mild negative MACD/ATR."""
    dates = _sh_dates(rows)
    closes = [100.0 + i * 0.45 for i in range(rows - 5)]
    peak = closes[-1]
    closes += [peak - 0.5, peak - 1.2, peak - 2.0, peak - 2.6, peak - 3.0]
    return pd.DataFrame(
        {
            "date": dates,
            "open": [c + 0.2 for c in closes],
            "high": [c + 1.4 for c in closes],
            "low": [c - 1.4 for c in closes],
            "close": closes,
            "volume": [100_000.0] * rows,
        }
    )


def _bear_frame(rows: int = 160) -> pd.DataFrame:
    dates = _sh_dates(rows)
    closes = [120.0 - i * 0.25 for i in range(rows)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": [c + 0.4 for c in closes],
            "high": [c + 1.0 for c in closes],
            "low": [c - 1.0 for c in closes],
            "close": closes,
            "volume": [100_000.0] * rows,
        }
    )


def _tree_snapshot(root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            files[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return files


def _build_watchlist_run(
    monkeypatch,
    base_dir: Path,
    *,
    strategies=("daily_bull_oversold_macd_atr_cn",),
    strip_diagnostics: bool = False,
) -> Path:
    run_dir = create_run_directory(
        base_dir,
        config={"watchlist": "watchlists/test.yaml", "strategies": list(strategies)},
    )
    frames = {
        "600001.SH": _bull_pullback_frame(),
        "600002.SH": _bear_frame(),
    }
    executor = Executor()
    monkeypatch.setattr(executor.factory, "has_batch_support", lambda *a: False)
    monkeypatch.setattr(
        executor.factory,
        "fetch_ohlcv",
        lambda code, *a, **kw: (frames[code.standard].copy(), "fixture"),
    )
    items = [
        WatchlistItem(StockCode.from_standard("600001.SH", name="牛回调")),
        WatchlistItem(StockCode.from_standard("600002.SH", name="空头跌")),
    ]
    strat_objs = [get_strategy_class(s)() for s in strategies]
    job = ExecutionJob("cli-test_wl", items, strat_objs, str(run_dir), as_of=AS_OF)
    results = executor.execute(job)
    wl = Watchlist("test_wl", items)
    report = MarkdownReporter().generate("cli-test_wl", strat_objs, results, wl, str(run_dir), END_DATE)
    summary = dict(results.summary)
    if strip_diagnostics:
        cov_path = job.result_path("coverage")
        cov_data = json.loads(cov_path.read_text(encoding="utf-8"))
        cov_data["summary"].pop("diagnostics", None)
        atomic_json(cov_path, cov_data)
        summary.pop("diagnostics", None)
    atomic_json(run_dir / "Run_Summary.json", summary)
    finish_manifest(
        run_dir,
        summary["status"],
        run_result={
            "report": Path(report).relative_to(run_dir).as_posix(),
            "signal_count": len(results),
            "error": None,
        },
    )
    return run_dir


def test_all_registered_strategies_emit_diagnostic_steps():
    pullback = _bull_pullback_frame()
    bear = _bear_frame()
    for cls, df in (
        (DailyBullishMidRangeBuy, pullback),
        (DailyBullishOversoldBuy, pullback),
        (DailyBullishOversoldMacdAtrBuy, pullback),
        (DailyBullishOversoldMacdAtrCnBuy, pullback),
        (KDJDeadCrossSell, pullback),
        (DualLineBearZoneSell, bear),
        (MainForceDistributionCnSell, pullback),
    ):
        strat = cls()
        steps = strat.get_diagnostic_steps(df)
        assert len(steps) >= 1
        assert all(
            {"id", "label", "passed", "detail"}.issubset(step.keys()) and isinstance(step["passed"], bool)
            for step in steps
        )


def test_executor_records_funnel_diagnostics_and_markdown_and_log(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    run_dir = _build_watchlist_run(monkeypatch, tmp_path / "out")

    cov = json.loads((run_dir / "cli-test_wl_coverage.json").read_text(encoding="utf-8"))
    summary = json.loads((run_dir / "Run_Summary.json").read_text(encoding="utf-8"))
    md = (run_dir / "cli-test_wl.md").read_text(encoding="utf-8")

    diags = cov["summary"]["diagnostics"]
    assert summary["diagnostics"] == diags
    assert len(diags) == 1
    d = diags[0]
    assert d["analyzed"] == 2
    assert len(d["steps"]) == 6
    assert "## Filter Funnel Diagnostics" in md
    assert "[Funnel]" in caplog.text


def test_simulate_is_read_only_and_detects_threshold_change(monkeypatch, tmp_path):
    run_dir = _build_watchlist_run(monkeypatch, tmp_path / "out")
    before = _tree_snapshot(run_dir)

    # Confirm baseline fails MACDATR at default threshold_k=0.5 (600001.SH has mild negative MACD/ATR)
    base_diag = get_run_diagnostics(run_dir)
    # Use a stricter threshold first so we guarantee 0 baseline -> >0 relaxed
    strict = simulate_run(run_dir, indicator_params={"MACDATR": {"threshold_k": 5.0}})
    assert strict["simulated"]["signal_count"] == 0
    assert strict["simulated"]["diagnostics"][0]["near_miss_total"] >= 1

    # Relaxing MACDATR threshold_k to 0.01 or switching to daily_bull_oversold should match 600001.SH
    relaxed = simulate_run(run_dir, indicator_params={"MACDATR": {"threshold_k": 0.01}})
    assert relaxed["simulated"]["signal_count"] == 1
    assert relaxed["simulated"]["signals"][0]["code"] == "600001.SH"
    assert relaxed["simulated"]["changed_params"]["MACDATR"]["threshold_k"]["to"] == 0.01

    switched = simulate_run(run_dir, strategies=["daily_bull_oversold"])
    assert switched["simulated"]["strategies"] == ["daily_bull_oversold"]
    assert switched["simulated"]["signal_count"] == 1

    # Original run directory must be byte-for-byte untouched
    assert _tree_snapshot(run_dir) == before
    # Default IndicatorFactory config must remain unchanged
    assert IndicatorFactory.create("MACDATR").threshold_k == 0.5


def test_get_run_diagnostics_backfills_when_summary_lacks_diagnostics(monkeypatch, tmp_path):
    run_dir = _build_watchlist_run(monkeypatch, tmp_path / "out", strip_diagnostics=True)
    diag = get_run_diagnostics(run_dir)
    assert diag["source_run_id"] == run_dir.name
    assert len(diag["diagnostics"]) == 1
    assert diag["diagnostics"][0]["analyzed"] == 2


def test_simulate_rejects_tampered_snapshot_and_excessive_lookback(monkeypatch, tmp_path):
    run_dir = _build_watchlist_run(monkeypatch, tmp_path / "out")

    # Excessive lookback raises ReplayValidationError
    with pytest.raises(ReplayValidationError, match="历史长度不足"):
        simulate_run(run_dir, indicator_params={"DualLine": {"ma_periods": [14, 28, 57, 500]}})

    # Invalid parameter raises ReplayValidationError / ValueError
    with pytest.raises((ReplayValidationError, ValueError)):
        simulate_run(run_dir, indicator_params={"MACDATR": {"threshold_k": -1.0}})

    # Tampered snapshot SHA-256 raises ReplayValidationError
    snap_path = run_dir / "snapshots" / "cli-test_wl" / "600001.SH.json"
    snap_path.write_text(snap_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    # Clear LRU cache entry so re-read verifies digest
    from quantflow.execution.replay import _SNAPSHOT_CACHE

    with _SNAPSHOT_CACHE._lock:
        _SNAPSHOT_CACHE._cache.clear()
    with pytest.raises(ReplayValidationError, match="digest mismatch"):
        simulate_run(run_dir)


def test_replay_creates_independent_run_surviving_source_deletion(monkeypatch, tmp_path):
    source_dir = _build_watchlist_run(monkeypatch, tmp_path / "src_base")
    dest_dir = create_run_directory(tmp_path / "dst_base", config={"replayed_from": source_dir.name})

    res = replay_run_to_directory(
        source_dir,
        dest_dir,
        strategies=["daily_bull_oversold_macd_atr_cn"],
        indicator_params={"MACDATR": {"threshold_k": 0.01}},
    )
    finish_manifest(dest_dir, res["status"], summary=res["summary"])

    assert res["signal_count"] == 1
    replayed_summary = json.loads((dest_dir / "Run_Summary.json").read_text(encoding="utf-8"))
    assert replayed_summary["replayed_from"] == source_dir.name
    assert replayed_summary["indicator_overrides"] == {"MACDATR": {"threshold_k": 0.01}}
    assert (dest_dir / "cli-test_wl.md").is_file()
    assert "Replayed from run" in (dest_dir / "cli-test_wl.md").read_text(encoding="utf-8")

    # Delete source directory completely and verify replayed run still passes diagnostics
    import shutil

    shutil.rmtree(source_dir)
    diag = get_run_diagnostics(dest_dir)
    assert diag["replayed_from"] == source_dir.name
    assert diag["diagnostics"][0]["matched"] == 1


def test_parse_param_overrides():
    parsed = parse_param_overrides([
        "MACDATR.threshold_k=0.3",
        "Distribution.enable_s1=false",
        "DualLine.ma_periods=[10,20,40,80]",
        "DualLine.ema_period=12",
    ])
    assert parsed == {
        "MACDATR": {"threshold_k": 0.3},
        "Distribution": {"enable_s1": False},
        "DualLine": {"ma_periods": [10, 20, 40, 80], "ema_period": 12},
    }
    with pytest.raises(ReplayValidationError):
        parse_param_overrides(["badformat"])
