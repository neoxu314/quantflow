"""CLI entry points sharing the same scan and execution services as the Web UI."""

import argparse
import logging
from datetime import datetime
from pathlib import Path

from quantflow.artifacts import (
    atomic_json,
    create_run_directory,
    finish_manifest,
    register_artifact,
)
from quantflow.config.logging import setup_logging
from quantflow.control import ExecutionCancelled

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _log_run(output, label):
    path = setup_logging(output, label)
    if path:
        register_artifact(path)


def stock_scan():
    from quantflow.execution.scanner import scan_stock

    parser = argparse.ArgumentParser(description="Scan a stock; each run has its own directory")
    parser.add_argument("--code", required=True)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--indicator", default="kdj,dual_line")
    parser.add_argument("--output")
    args = parser.parse_args()
    cfg = {
        "code": args.code,
        "start_date": args.start,
        "end_date": args.end,
        "indicators": [n.strip() for n in args.indicator.split(",")],
    }
    output = None
    try:
        output = create_run_directory(args.output or PROJECT_ROOT / "output/cli_scans", config=cfg)
        _log_run(output, "stock_scan")
        report, bars, metadata = scan_stock(cfg, output)
        finish_manifest(output, "completed", summary=metadata)
        logger.info("Saved %d bars: %s", bars, report)
        return 0
    except (KeyboardInterrupt, ExecutionCancelled):
        if output:
            finish_manifest(output, "cancelled")
        return 130
    except Exception as exc:
        if output:
            finish_manifest(output, "failed", error=str(exc))
        logger.error("Stock scan failed: %s", exc)
        return 1


def watchlist_run():
    from quantflow.config.lookback import compute_days_back
    from quantflow.execution.executor import Executor
    from quantflow.execution.job import ExecutionJob
    from quantflow.execution.watchlist import Watchlist
    from quantflow.orchestration.registry import get_strategy_class
    from quantflow.reports.markdown import MarkdownReporter

    parser = argparse.ArgumentParser(description="Run watchlist with explicit coverage")
    parser.add_argument("--watchlist", required=True)
    parser.add_argument("--output", default="./output")
    parser.add_argument("--strategies", default="daily_bull_oversold,daily_bull_mid_range")
    parser.add_argument("--days-back", type=int)
    args = parser.parse_args()
    output = None
    try:
        output = create_run_directory(args.output, config=vars(args))
        _log_run(output, "watchlist_run")
        wl = Watchlist.load(args.watchlist)
        strategies = [get_strategy_class(s.strip())() for s in args.strategies.split(",")]
        days = compute_days_back(strategies, args.days_back)
        if days <= 0:
            raise ValueError("days-back must be positive")
        job = ExecutionJob(f"cli-{wl.name}", wl.items, strategies, str(output), days)
        results = Executor().execute(job)
        report = MarkdownReporter().generate(
            job.name, strategies, results, wl, str(output), datetime.now().strftime("%Y-%m-%d")
        )
        atomic_json(output / "Run_Summary.json", results.summary)
        finish_manifest(output, results.summary["status"], summary=results.summary)
        logger.info("%s; report: %s", results.summary, report)
        return {"completed": 0, "partial": 2, "failed": 1}[results.summary["status"]]
    except (KeyboardInterrupt, ExecutionCancelled):
        if output:
            finish_manifest(output, "cancelled")
        return 130
    except Exception as exc:
        if output:
            finish_manifest(output, "failed", error=str(exc))
        logger.error("Watchlist run failed: %s", exc)
        return 1


def task_run():
    from quantflow.orchestration.app import Orchestrator
    from quantflow.orchestration.loader import TaskConfig

    parser = argparse.ArgumentParser(description="Run task configuration")
    parser.add_argument("--config", required=True)
    parser.add_argument("--output")
    parser.add_argument("--daily", action="store_true")
    args = parser.parse_args()
    try:
        app = Orchestrator(TaskConfig.load(args.config), args.output, args.daily)
        app.run()
        logger.info("%s; report: %s", app.last_summary, app.report_path)
        return {"completed": 0, "partial": 2, "failed": 1}[app.last_summary["status"]]
    except (KeyboardInterrupt, ExecutionCancelled):
        return 130
    except Exception as exc:
        logger.error("Task run failed: %s", exc)
        return 1


def _print_diagnostics_report(payload: dict, *, simulated: bool) -> None:
    from quantflow.execution.diagnostics import format_funnel_log

    print(
        f"Run: {payload['source_run_id']} ({payload['run_type']}) | "
        f"Task: {payload['task_name']} | As-of: {payload.get('as_of') or '-'} | "
        f"Adjust: {payload.get('adjust') or '-'}"
    )
    if simulated:
        base = payload["baseline"]
        sim = payload["simulated"]
        delta = sim["signal_count"] - base["signal_count"]
        sign = "+" if delta > 0 else ""
        print(
            f"[READ-ONLY SIMULATION] Signals: {base['signal_count']} -> {sim['signal_count']} "
            f"({sign}{delta}) in {sim['duration_ms']}ms"
        )
        print(f"Strategies: {', '.join(sim['strategies'])}")
        if sim["changed_params"]:
            changes = [
                f"{ind}.{k}: {diff['from']} -> {diff['to']}"
                for ind, params in sim["changed_params"].items()
                for k, diff in params.items()
            ]
            print(f"Changed params: {', '.join(changes)}")
        print(format_funnel_log(sim["diagnostics"]))
        if sim["signals"]:
            print("Matched signals:")
            for item in sim["signals"]:
                reasons = "; ".join(item.get("reasons") or [])
                print(f"  - {item['code']} {item.get('name', '')}: {reasons}")
    else:
        print(f"Strategies: {', '.join(payload['strategies'])}")
        print(format_funnel_log(payload["diagnostics"]))


def diagnose():
    import json

    from quantflow.execution.replay import (
        get_run_diagnostics,
        parse_param_overrides,
        simulate_run,
    )

    parser = argparse.ArgumentParser(
        description=(
            "Inspect filter funnel diagnostics or run a read-only parameter simulation "
            "on saved snapshots"
        )
    )
    parser.add_argument("--run", required=True, help="Path to an existing run directory")
    parser.add_argument("--task", help="Task name (for multi-task runs)")
    parser.add_argument("--strategies", help="Comma-separated strategy IDs for what-if simulation")
    parser.add_argument(
        "--param",
        action="append",
        default=[],
        help="Indicator parameter override in Indicator.key=value format (repeatable)",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args()
    try:
        strat_list = (
            [s.strip() for s in args.strategies.split(",") if s.strip()]
            if args.strategies is not None
            else None
        )
        overrides = parse_param_overrides(args.param)
        is_sim = strat_list is not None or bool(overrides)
        if is_sim:
            payload = simulate_run(
                args.run,
                task_name=args.task,
                strategies=strat_list,
                indicator_params=overrides,
            )
        else:
            payload = get_run_diagnostics(args.run, task_name=args.task)
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            _print_diagnostics_report(payload, simulated=is_sim)
        return 0
    except Exception as exc:
        logger.error("Diagnose failed: %s", exc)
        return 1


def replay():
    from quantflow.execution.replay import (
        load_run_descriptor,
        parse_param_overrides,
        replay_run_to_directory,
        validate_replay_request,
    )

    parser = argparse.ArgumentParser(
        description=(
            "Replay an existing run offline from its verified snapshots "
            "into a new run directory"
        )
    )
    parser.add_argument(
        "--from", dest="source_run", required=True, help="Path to source run directory"
    )
    parser.add_argument("--output", help="Base output directory for the new replayed run")
    parser.add_argument("--task", help="Task name to apply strategy overrides to (for task runs)")
    parser.add_argument("--strategies", help="Comma-separated strategy IDs")
    parser.add_argument(
        "--param",
        action="append",
        default=[],
        help="Indicator parameter override in Indicator.key=value format (repeatable)",
    )
    args = parser.parse_args()
    output = None
    try:
        strat_list = (
            [s.strip() for s in args.strategies.split(",") if s.strip()]
            if args.strategies is not None
            else None
        )
        overrides = parse_param_overrides(args.param)
        desc = load_run_descriptor(args.source_run)
        validated = validate_replay_request(
            args.source_run,
            task_name=args.task,
            strategies=strat_list,
            indicator_params=overrides,
            expected_run_id=desc.run_id,
        )
        source_resolved = Path(args.source_run).resolve()
        default_base = (
            source_resolved.parent.parent
            if source_resolved.parent.name == "runs"
            else PROJECT_ROOT / "output"
        )
        base = Path(args.output) if args.output else default_base
        cfg = {
            "replayed_from": validated["source_run_id"],
            "replayed_from_path": str(source_resolved),
            "replay_task": args.task,
            "strategies": validated["effective_strategies"],
            "indicator_overrides": overrides,
        }
        output = create_run_directory(base, config=cfg)
        _log_run(output, "replay")
        result = replay_run_to_directory(
            source_resolved,
            output,
            task_name=args.task,
            strategies=strat_list,
            indicator_params=overrides,
            expected_run_id=desc.run_id,
        )
        finish_manifest(output, result["status"], summary=result["summary"])
        logger.info("%s; report: %s", result["summary"], result["report_path"])
        return {"completed": 0, "partial": 2, "failed": 1}[result["status"]]
    except (KeyboardInterrupt, ExecutionCancelled):
        if output:
            finish_manifest(output, "cancelled")
        return 130
    except Exception as exc:
        if output:
            finish_manifest(output, "failed", error=str(exc))
        logger.error("Replay failed: %s", exc)
        return 1


def web():
    from quantflow.web.config import WebConfig
    from quantflow.web.server import start_server

    start_server(WebConfig.load())


# Keep installed command entry points functional.
scan = stock_scan
monitor = watchlist_run


if __name__ == "__main__":
    import sys

    commands = {
        "stock_scan": stock_scan,
        "scan": stock_scan,
        "watchlist_run": watchlist_run,
        "monitor": watchlist_run,
        "task_run": task_run,
        "tasks": task_run,
        "diagnose": diagnose,
        "replay": replay,
        "web": web,
    }
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        print(
            "Usage: python -m quantflow.cli "
            "<stock_scan|watchlist_run|task_run|diagnose|replay|web>"
        )
        raise SystemExit(2)
    command = sys.argv[1]
    sys.argv = sys.argv[1:]
    raise SystemExit(commands[command]())
