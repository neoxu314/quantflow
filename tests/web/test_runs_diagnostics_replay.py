"""Web API and RunEngine tests for diagnostics, read-only simulate, and snapshot replay."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from quantflow.artifacts import atomic_json, create_run_directory, finish_manifest
from quantflow.data.trading_calendar import CALENDARS, session_schedule
from quantflow.execution.executor import Executor
from quantflow.execution.job import ExecutionJob
from quantflow.execution.watchlist import Watchlist
from quantflow.orchestration.registry import get_strategy_class
from quantflow.reports.markdown import MarkdownReporter

END_DATE = "2026-11-18"
AS_OF = "2026-11-18T14:00:00+00:00"


def _bull_pullback_frame(rows: int = 160) -> pd.DataFrame:
    cal = CALENDARS["SH"]
    year = pd.Timestamp(END_DATE).year
    dates = session_schedule(cal, year - 1).index.union(session_schedule(cal, year).index)
    dates = dates[dates <= pd.Timestamp(END_DATE)][-rows:]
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


@pytest.fixture
def engine_app():
    from fastapi import FastAPI

    from quantflow.web.api import runs as runs_api
    from quantflow.web.engine import RunEngine, RunHistory, RunQueue, SSEManager

    history = RunHistory()
    sse = SSEManager()
    queue = RunQueue()
    engine = RunEngine(queue=queue, history=history, sse=sse)
    runs_api._set_engine(engine)

    app = FastAPI()
    app.include_router(runs_api.router)
    yield app, engine, history
    engine.stop_processing()


def _create_completed_watchlist_run(monkeypatch, tmp_path, history) -> tuple[str, Path]:
    wl_path = tmp_path / "wl.yaml"
    wl_path.write_text("name: DemoWL\nitems:\n- code: 600001.SH\n  name: Demo\n", encoding="utf-8")
    cfg = {
        "watchlist": str(wl_path),
        "strategies": ["daily_bull_oversold_macd_atr_cn"],
        "days_back": None,
        "output_path": str(tmp_path / "runs_out"),
    }
    run_id = history.create_run("DemoWL Monitor", "watchlist_run", cfg)
    run_dir = create_run_directory(tmp_path / "runs_out", run_id=run_id, config=cfg)

    df = _bull_pullback_frame()
    executor = Executor()
    monkeypatch.setattr(executor.factory, "has_batch_support", lambda *a: False)
    monkeypatch.setattr(executor.factory, "fetch_ohlcv", lambda code, *a, **kw: (df.copy(), "fixture"))
    wl = Watchlist.load(str(wl_path))
    strats = [get_strategy_class("daily_bull_oversold_macd_atr_cn")()]
    job = ExecutionJob("web-DemoWL", wl.items, strats, str(run_dir), as_of=AS_OF)
    results = executor.execute(job)
    report = MarkdownReporter().generate("web-DemoWL", strats, results, wl, str(run_dir), END_DATE)
    atomic_json(run_dir / "Run_Summary.json", results.summary)
    finish_manifest(
        run_dir,
        results.summary["status"],
        run_result={
            "report": Path(report).relative_to(run_dir).as_posix(),
            "signal_count": len(results),
            "error": None,
        },
    )
    history.update_status(
        run_id,
        "completed",
        output_path=str(run_dir),
        report_path=str(report),
        signal_count=len(results),
    )
    return run_id, run_dir


def test_diagnostics_simulate_and_replay_endpoints(monkeypatch, tmp_path, engine_app):
    app, engine, history = engine_app
    client = TestClient(app)

    # Stock scan is gracefully unsupported
    scan_id = history.create_run("Scan", "stock_scan", {"code": "600001.SH"})
    history.update_status(scan_id, "completed", output_path=str(tmp_path))
    scan_diag = client.get(f"/api/runs/{scan_id}/diagnostics")
    assert scan_diag.status_code == 200
    assert scan_diag.json()["supported"] is False

    # Completed watchlist run diagnostics
    run_id, run_dir = _create_completed_watchlist_run(monkeypatch, tmp_path, history)
    before_manifest = hashlib.sha256((run_dir / "manifest.json").read_bytes()).hexdigest()

    diag_resp = client.get(f"/api/runs/{run_id}/diagnostics")
    assert diag_resp.status_code == 200
    diag = diag_resp.json()
    assert diag["supported"] is True
    assert diag["strategies"] == ["daily_bull_oversold_macd_atr_cn"]
    assert len(diag["diagnostics"][0]["steps"]) == 6

    # Read-only simulate
    sim_resp = client.post(
        f"/api/runs/{run_id}/simulate",
        json={
            "strategies": ["daily_bull_oversold_macd_atr_cn"],
            "indicator_params": {"MACDATR": {"threshold_k": 0.01}},
        },
    )
    assert sim_resp.status_code == 200
    sim = sim_resp.json()
    assert sim["ok"] is True
    assert sim["simulated"]["signal_count"] == 1
    assert sim["simulated"]["changed_params"]["MACDATR"]["threshold_k"]["to"] == 0.01
    # Original run untouched
    assert hashlib.sha256((run_dir / "manifest.json").read_bytes()).hexdigest() == before_manifest

    # Invalid simulate param returns 400
    bad_sim = client.post(
        f"/api/runs/{run_id}/simulate",
        json={"indicator_params": {"MACDATR": {"threshold_k": -5}}},
    )
    assert bad_sim.status_code == 400

    # Replay creates a brand-new independent run executed by RunEngine without network calls
    replay_resp = client.post(
        f"/api/runs/{run_id}/replay",
        json={
            "strategies": ["daily_bull_oversold_macd_atr_cn"],
            "indicator_params": {"MACDATR": {"threshold_k": 0.01}},
        },
    )
    assert replay_resp.status_code == 200
    new_id = replay_resp.json()["run_id"]
    assert new_id != run_id

    # isolated_run_state patches start_processing; drive worker execution directly.
    engine._execute_run(new_id)
    new_run = client.get(f"/api/runs/{new_id}").json()["run"]
    assert new_run["status"] == "completed"
    assert new_run["signal_count"] == 1
    assert new_run["config"]["replayed_from"] == run_id
    assert Path(new_run["report_path"]).is_file()
    replayed_summary = json.loads((Path(new_run["output_path"]) / "Run_Summary.json").read_text())
    assert replayed_summary["replayed_from"] == run_id
