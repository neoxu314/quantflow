"""Snapshot-based filter diagnostics, read-only what-if simulation, and run replay."""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

from quantflow.artifacts import MANIFEST, atomic_json, atomic_text, json_value, safe_name
from quantflow.config.loader import ConfigLoader
from quantflow.config.lookback import compute_days_back
from quantflow.control import check_cancelled
from quantflow.data import StockCode
from quantflow.data.quality import normalize_ohlcv, tradable_bars
from quantflow.execution.diagnostics import (
    StrategyFunnelCollector,
    format_funnel_log,
)
from quantflow.execution.executor import Executor, InsufficientHistoryError, ProgressEvent
from quantflow.execution.job import ExecutionJob
from quantflow.execution.storage import ScanResults, StockOutcome, Storage
from quantflow.execution.watchlist import Watchlist, WatchlistItem
from quantflow.indicators.factory import IndicatorFactory
from quantflow.orchestration.registry import STRATEGY_REGISTRY, get_strategy_class
from quantflow.reports.markdown import MarkdownReporter

_RESERVED_CONTEXT_FILES = {"manifest.json", "Run_Summary.json", "Combined_Results.json"}


class ReplayValidationError(ValueError):
    """Raised when a run directory, snapshots, or override parameters cannot be replayed."""


@dataclass
class _TaskDescriptor:
    name: str
    artifact_stem: str
    task_number: Optional[int]
    context_path: Path
    coverage_path: Path
    snapshot_subdir: Path
    context: dict[str, Any]
    coverage: dict[str, Any]
    strategy_ids: list[str]
    indicator_params: dict[str, dict[str, Any]]
    adjust: str
    as_of: Optional[str]
    days_back: int
    items: list[dict[str, Any]]


@dataclass
class _RunDescriptor:
    run_dir: Path
    run_id: str
    run_type: str
    manifest: dict[str, Any]
    manifest_sha256: str
    summary: dict[str, Any]
    tasks: list[_TaskDescriptor]


@dataclass
class _CachedStockSnapshot:
    code: str
    name: str
    item: WatchlistItem
    stock_code: StockCode
    outcome: dict[str, Any]
    snapshot_rel_path: str
    tradable_df: pd.DataFrame


class _SnapshotFrameCache:
    """Thread-safe LRU cache holding parsed tradable DataFrames for up to 2 (run, task) pairs."""

    def __init__(self, max_entries: int = 2):
        self._max_entries = max_entries
        self._lock = threading.RLock()
        self._cache: OrderedDict[tuple[str, str, str], list[_CachedStockSnapshot]] = OrderedDict()

    def get_or_load(
        self,
        run_desc: _RunDescriptor,
        task: _TaskDescriptor,
    ) -> list[_CachedStockSnapshot]:
        key = (str(run_desc.run_dir.resolve()), task.name, run_desc.manifest_sha256)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

        loaded = _load_verified_task_snapshots(run_desc.run_dir, task)
        with self._lock:
            self._cache[key] = loaded
            self._cache.move_to_end(key)
            while len(self._cache) > self._max_entries:
                self._cache.popitem(last=False)
        return loaded


_SNAPSHOT_CACHE = _SnapshotFrameCache(max_entries=2)


def _coerce_param_scalar(raw_val: str) -> Any:
    text = raw_val.strip()
    lower = text.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ReplayValidationError(f"Invalid list parameter value: {raw_val!r}") from exc
        if not isinstance(parsed, list) or not parsed:
            raise ReplayValidationError(f"List parameter must be non-empty: {raw_val!r}")
        coerced: list[Any] = []
        for elem in parsed:
            if isinstance(elem, bool) or not isinstance(elem, (int, float)):
                raise ReplayValidationError(f"List parameter elements must be numeric: {raw_val!r}")
            if isinstance(elem, float) and not math.isfinite(elem):
                raise ReplayValidationError(f"Non-finite number in list parameter: {raw_val!r}")
            coerced.append(elem)
        return coerced
    if text and all(c in "+-0123456789" for c in text):
        try:
            return int(text)
        except ValueError:
            pass
    try:
        num = float(text)
    except ValueError as exc:
        raise ReplayValidationError(
            f"Unsupported parameter value {raw_val!r}; expected number, boolean, or JSON array"
        ) from exc
    if not math.isfinite(num):
        raise ReplayValidationError(f"Parameter value must be finite: {raw_val!r}")
    return num


def parse_param_overrides(raw_specs: Optional[List[str]]) -> Dict[str, Dict[str, Any]]:
    """Parse CLI ``Indicator.param=value`` overrides into a nested dict."""
    result: Dict[str, Dict[str, Any]] = {}
    for spec in raw_specs or []:
        if "=" not in spec:
            raise ReplayValidationError(f"Invalid --param '{spec}'; expected Indicator.param=value")
        lhs, rhs = spec.split("=", 1)
        if "." not in lhs:
            raise ReplayValidationError(f"Invalid --param '{spec}'; expected Indicator.param=value")
        ind_name, param_name = lhs.split(".", 1)
        ind_name = ind_name.strip()
        param_name = param_name.strip()
        if not ind_name or not param_name:
            raise ReplayValidationError(
                f"Invalid --param '{spec}'; indicator and param must be non-empty"
            )
        result.setdefault(ind_name, {})[param_name] = _coerce_param_scalar(rhs)
    return result


def _validate_override_value(val: Any, path: str) -> Any:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        if isinstance(val, float) and not math.isfinite(val):
            raise ReplayValidationError(f"Non-finite number for {path}")
        return val
    if isinstance(val, list):
        if not val:
            raise ReplayValidationError(f"Empty list for {path}")
        return [_validate_override_value(elem, f"{path}[]") for elem in val]
    raise ReplayValidationError(f"Unsupported parameter type for {path}: {type(val).__name__}")


def coerce_indicator_param_overrides(
    raw_overrides: Optional[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Validate and normalize nested ``{Indicator: {param: value}}`` overrides."""
    if raw_overrides is None:
        return {}
    if not isinstance(raw_overrides, dict):
        raise ReplayValidationError("indicator_params must be a JSON object")
    cleaned: Dict[str, Dict[str, Any]] = {}
    for ind_name, params in raw_overrides.items():
        if not isinstance(ind_name, str) or not ind_name.strip():
            raise ReplayValidationError("Indicator name must be a non-empty string")
        if not isinstance(params, dict):
            raise ReplayValidationError(f"Parameters for '{ind_name}' must be an object")
        cleaned[ind_name] = {
            str(k): _validate_override_value(v, f"{ind_name}.{k}")
            for k, v in params.items()
        }
    return cleaned


def _resolve_strategy_ids(
    execution_strategies: list[str],
    manifest_config: dict[str, Any],
    is_watchlist_run: bool,
) -> list[str]:
    if is_watchlist_run:
        cfg_strategies = manifest_config.get("strategies")
        if (
            isinstance(cfg_strategies, list)
            and cfg_strategies
            and len(cfg_strategies) == len(execution_strategies)
        ):
            return [str(s) for s in cfg_strategies]

    name_to_id: dict[str, str] = {}
    for sid, cls in STRATEGY_REGISTRY.items():
        try:
            name_to_id[cls().name] = sid
        except Exception:
            pass

    resolved: list[str] = []
    for raw in execution_strategies:
        if raw in STRATEGY_REGISTRY:
            resolved.append(raw)
        elif raw in name_to_id:
            resolved.append(name_to_id[raw])
        else:
            raise ReplayValidationError(f"Unknown or unregistered strategy in run context: {raw}")
    return resolved


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReplayValidationError(f"Cannot read {label} ({path.name}): {exc}") from exc
    if not isinstance(data, dict):
        raise ReplayValidationError(f"Invalid {label} structure in {path.name}")
    return data


def load_run_descriptor(
    run_dir: str | Path,
    *,
    expected_run_id: Optional[str] = None,
) -> _RunDescriptor:
    """Inspect a run directory and verify manifest/context/coverage metadata."""
    root = Path(run_dir)
    if not root.is_dir():
        raise ReplayValidationError(f"Run directory not found: {run_dir}")
    root_resolved = root.resolve()
    manifest_path = root_resolved / MANIFEST
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ReplayValidationError("Run has no verified manifest.json (legacy or incomplete run)")
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ReplayValidationError(f"Invalid manifest.json: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise ReplayValidationError("Unsupported or invalid manifest schema_version")
    run_id = str(manifest.get("run_id") or "")
    if not run_id:
        raise ReplayValidationError("Manifest is missing run_id")
    if expected_run_id and run_id != expected_run_id:
        raise ReplayValidationError(
            f"Manifest run_id mismatch: expected {expected_run_id}, got {run_id}"
        )

    summary_path = root_resolved / "Run_Summary.json"
    summary = _read_json(summary_path, "Run_Summary.json") if summary_path.is_file() else {}
    config = manifest.get("config") if isinstance(manifest.get("config"), dict) else {}

    tasks: list[_TaskDescriptor] = []
    task_dirs_map = summary.get("task_directories")
    if isinstance(task_dirs_map, dict) and task_dirs_map:
        ordered_dirs = [
            (str(tname), root_resolved / str(rel))
            for tname, rel in task_dirs_map.items()
        ]
        run_type = "task_run"
    else:
        tasks_dir = root_resolved / "tasks"
        numbered = sorted(tasks_dir.glob("*/context.json")) if tasks_dir.is_dir() else []
        if numbered:
            ordered_dirs = [(p.parent.name, p.parent) for p in numbered]
            run_type = "task_run"
        else:
            ordered_dirs = []
            run_type = "watchlist_run"

    if run_type == "task_run":
        for idx, (tname, tdir) in enumerate(ordered_dirs, start=1):
            tdir_resolved = tdir.resolve()
            if root_resolved not in tdir_resolved.parents and tdir_resolved != root_resolved:
                raise ReplayValidationError(f"Task directory escapes run root: {tdir}")
            ctx_path = tdir_resolved / "context.json"
            cov_path = tdir_resolved / "coverage.json"
            if not ctx_path.is_file() or not cov_path.is_file():
                continue
            ctx = _read_json(ctx_path, "task context")
            cov = _read_json(cov_path, "task coverage")
            execution = ctx.get("execution") or {}
            strat_ids = _resolve_strategy_ids(
                list(execution.get("strategies") or []), config, is_watchlist_run=False
            )
            display_name = str(ctx.get("task") or tname)
            tasks.append(
                _TaskDescriptor(
                    name=display_name,
                    artifact_stem=tdir_resolved.name,
                    task_number=idx,
                    context_path=ctx_path,
                    coverage_path=cov_path,
                    snapshot_subdir=root_resolved / "snapshots" / tdir_resolved.name,
                    context=ctx,
                    coverage=cov,
                    strategy_ids=strat_ids,
                    indicator_params=deepcopy(execution.get("indicators") or {}),
                    adjust=str(execution.get("adjust") or ConfigLoader().get_adjust()),
                    as_of=ctx.get("as_of") or summary.get("as_of"),
                    days_back=int(execution.get("days_back") or 365),
                    items=list(execution.get("items") or []),
                )
            )
    else:
        ctx_candidates = sorted(
            p for p in root_resolved.glob("*_context.json")
            if p.name not in _RESERVED_CONTEXT_FILES
        )
        for ctx_path in ctx_candidates:
            stem = ctx_path.name[: -len("_context.json")]
            cov_path = root_resolved / f"{stem}_coverage.json"
            if not cov_path.is_file():
                continue
            ctx = _read_json(ctx_path, "watchlist context")
            cov = _read_json(cov_path, "watchlist coverage")
            execution = ctx.get("execution") or {}
            strat_ids = _resolve_strategy_ids(
                list(execution.get("strategies") or []), config, is_watchlist_run=True
            )
            display_name = str(ctx.get("task") or stem)
            tasks.append(
                _TaskDescriptor(
                    name=display_name,
                    artifact_stem=stem,
                    task_number=None,
                    context_path=ctx_path,
                    coverage_path=cov_path,
                    snapshot_subdir=root_resolved / "snapshots" / stem,
                    context=ctx,
                    coverage=cov,
                    strategy_ids=strat_ids,
                    indicator_params=deepcopy(execution.get("indicators") or {}),
                    adjust=str(execution.get("adjust") or ConfigLoader().get_adjust()),
                    as_of=ctx.get("as_of") or summary.get("as_of"),
                    days_back=int(execution.get("days_back") or 365),
                    items=list(execution.get("items") or []),
                )
            )

    if not tasks:
        raise ReplayValidationError(
            "No strategy context/coverage artifacts found; "
            "stock scans and unfinished runs cannot be simulated or replayed."
        )

    return _RunDescriptor(
        run_dir=root_resolved,
        run_id=run_id,
        run_type=run_type,
        manifest=manifest,
        manifest_sha256=manifest_sha,
        summary=summary,
        tasks=tasks,
    )


def _select_task(run_desc: _RunDescriptor, task_name: Optional[str]) -> _TaskDescriptor:
    if not task_name:
        return run_desc.tasks[0]
    for task in run_desc.tasks:
        if task.name == task_name or task.artifact_stem == task_name:
            return task
    available = [t.name for t in run_desc.tasks]
    raise ReplayValidationError(f"Unknown task '{task_name}'. Available tasks: {available}")


def _resolve_snapshot_path(
    run_dir: Path,
    task: _TaskDescriptor,
    outcome: dict[str, Any],
) -> Path:
    code = str(outcome.get("code") or "")
    expected_name = f"{safe_name(code)}.json"
    candidates: list[Path] = []
    raw_path = outcome.get("snapshot_path")
    if isinstance(raw_path, str) and raw_path:
        p = Path(raw_path)
        if p.is_absolute():
            if run_dir in p.resolve().parents:
                candidates.append(p)
        else:
            candidates.append(run_dir / p)
    candidates.append(task.snapshot_subdir / expected_name)

    for cand in candidates:
        resolved = cand.resolve()
        if run_dir not in resolved.parents:
            continue
        if cand.is_symlink() or resolved.is_symlink():
            raise ReplayValidationError(f"Snapshot symlink is not allowed for {code}")
        if resolved.is_file() and resolved.name == expected_name:
            return resolved
    raise ReplayValidationError(f"Missing snapshot file for {code}")


def _load_verified_task_snapshots(
    run_dir: Path,
    task: _TaskDescriptor,
) -> list[_CachedStockSnapshot]:
    outcomes = task.coverage.get("outcomes") or []
    item_map = {
        str(it.get("code")): it
        for it in task.items
        if isinstance(it, dict) and it.get("code")
    }
    snapshots: list[_CachedStockSnapshot] = []
    for outcome in outcomes:
        if outcome.get("status") not in ("signal", "no_signal"):
            continue
        code_str = str(outcome.get("code") or "")
        snap_path = _resolve_snapshot_path(run_dir, task, outcome)
        content = snap_path.read_bytes()
        expected_sha = outcome.get("snapshot_sha256")
        if expected_sha and hashlib.sha256(content).hexdigest() != expected_sha:
            raise ReplayValidationError(f"Snapshot digest mismatch for {code_str}")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ReplayValidationError(f"Corrupted snapshot JSON for {code_str}: {exc}") from exc
        rows = payload.get("rows") or []
        if not rows:
            raise ReplayValidationError(f"Snapshot has no OHLCV rows for {code_str}")
        df = pd.DataFrame(rows)
        query_start = str(payload.get("query_start") or "")
        expected_session = str(
            payload.get("expected_session") or outcome.get("expected_session") or ""
        )
        clean = normalize_ohlcv(df, query_start, expected_session)
        clean.attrs.update(
            source=payload.get("source") or outcome.get("source"),
            adjust=payload.get("adjust") or task.adjust,
        )
        tdf = tradable_bars(clean)

        raw_item = dict(item_map.get(code_str) or {"code": code_str})
        wl_item = WatchlistItem.from_dict(raw_item)
        snapshots.append(
            _CachedStockSnapshot(
                code=code_str,
                name=wl_item.code.name or "",
                item=wl_item,
                stock_code=wl_item.code,
                outcome=dict(outcome),
                snapshot_rel_path=snap_path.relative_to(run_dir).as_posix(),
                tradable_df=tdf,
            )
        )
    if not snapshots:
        raise ReplayValidationError(
            f"No verified analyzed snapshots available for task '{task.name}'"
        )
    return snapshots


def _build_effective_indicator_params(
    strategy_ids: list[str],
    baseline_params: dict[str, dict[str, Any]],
    overrides: dict[str, dict[str, Any]],
) -> tuple[list[Any], dict[str, dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    """Resolve strategy instances, merged effective params, and diff vs baseline."""
    merged_base = deepcopy(baseline_params)
    with IndicatorFactory.override(merged_base):
        temp_strategies = [get_strategy_class(sid)() for sid in strategy_ids]
        req_indicators = Executor()._indicators(temp_strategies)
        for ind in req_indicators:
            merged_base.setdefault(ind.name, deepcopy(ind.params))

    effective = deepcopy(merged_base)
    for ind_name, upd in overrides.items():
        effective.setdefault(ind_name, {}).update(deepcopy(upd))

    with IndicatorFactory.override(effective):
        strategies = [get_strategy_class(sid)() for sid in strategy_ids]
        indicators = Executor()._indicators(strategies)
        effective_used = {ind.name: deepcopy(ind.params) for ind in indicators}

    changed: dict[str, dict[str, dict[str, Any]]] = {}
    for ind_name, new_params in effective_used.items():
        old_params = merged_base.get(ind_name, {})
        diffs = {}
        for p_key, new_val in new_params.items():
            old_val = old_params.get(p_key)
            if old_val != new_val:
                diffs[p_key] = {"from": old_val, "to": new_val}
        if diffs:
            changed[ind_name] = diffs

    return strategies, effective_used, changed


def _evaluate_snapshots_with_funnel(
    snapshots: list[_CachedStockSnapshot],
    task: _TaskDescriptor,
    strategy_instances: list[Any],
    *,
    executor: Optional[Executor] = None,
    on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    progress_offset: int = 0,
    progress_total: Optional[int] = None,
    dest_snapshot_dir: Optional[Path] = None,
) -> tuple[ScanResults, int]:
    """Evaluate cached snapshots offline and return ScanResults + insufficient count."""
    exec_inst = executor or Executor()
    indicators = exec_inst._indicators(strategy_instances)
    job = ExecutionJob(
        task.artifact_stem,
        [s.item for s in snapshots],
        strategy_instances,
        ".",
        task.days_back,
        as_of=task.as_of,
        adjust=task.adjust,
        task_number=task.task_number,
    )
    results = ScanResults(as_of=task.as_of)
    collectors = {s.name: StrategyFunnelCollector(s) for s in strategy_instances}

    # Carry forward non-analyzed original outcomes (error, stale, no_data, etc.)
    for raw_outcome in task.coverage.get("outcomes") or []:
        if raw_outcome.get("status") not in ("signal", "no_signal"):
            results.outcomes.append(
                StockOutcome(
                    code=str(raw_outcome.get("code", "")),
                    status=str(raw_outcome.get("status", "error")),
                    source=raw_outcome.get("source"),
                    bar_date=raw_outcome.get("bar_date"),
                    expected_session=raw_outcome.get("expected_session"),
                    error=raw_outcome.get("error"),
                    calendar_warning=raw_outcome.get("calendar_warning"),
                    missing_sessions=tuple(raw_outcome.get("missing_sessions") or ()),
                    unexpected_dates=tuple(raw_outcome.get("unexpected_dates") or ()),
                    confirmed_suspensions=tuple(raw_outcome.get("confirmed_suspensions") or ()),
                    listing_date=raw_outcome.get("listing_date"),
                    retryable_download=bool(raw_outcome.get("retryable_download", False)),
                )
            )

    insufficient_count = 0
    total = progress_total if progress_total is not None else len(snapshots)
    for idx, snap in enumerate(snapshots, start=1):
        check_cancelled()
        outcome = StockOutcome(
            code=snap.code,
            status="error",
            source=snap.outcome.get("source"),
            bar_date=snap.outcome.get("bar_date"),
            expected_session=snap.outcome.get("expected_session"),
            calendar_warning=snap.outcome.get("calendar_warning"),
            listing_date=snap.outcome.get("listing_date"),
        )
        if dest_snapshot_dir is not None:
            dest_file = dest_snapshot_dir / f"{safe_name(snap.code)}.json"
            outcome.snapshot_path = str(dest_file)
            outcome.snapshot_sha256 = snap.outcome.get("snapshot_sha256")

        result_item = None
        per_strategy_diag = None
        try:
            result_item, per_strategy_diag = exec_inst._evaluate_single(
                snap.item, snap.stock_code, snap.tradable_df.copy(), job, indicators=indicators
            )
            outcome.status = "signal" if result_item else "no_signal"
        except InsufficientHistoryError as exc:
            outcome.status = "insufficient"
            outcome.error = str(exc)
            insufficient_count += 1
        except Exception as exc:
            outcome.status = "error"
            outcome.error = str(exc)

        results.outcomes.append(outcome)
        if result_item is not None:
            results.append(result_item)
        if per_strategy_diag is not None and outcome.status in ("signal", "no_signal"):
            for sname, sdiag in per_strategy_diag.items():
                if sname in collectors:
                    collectors[sname].record(
                        snap.code,
                        snap.name,
                        bool(sdiag.get("matched")),
                        sdiag.get("steps"),
                    )
        if on_progress is not None:
            on_progress(
                ProgressEvent(
                    "stock_done",
                    progress_offset + idx,
                    total,
                    snap.code,
                    f"{snap.code}: {outcome.status}",
                    "info" if outcome.status in ("signal", "no_signal") else "warning",
                    task.name,
                )
            )

    if collectors:
        results.diagnostics = [c.to_dict() for c in collectors.values()]
    return results, insufficient_count


def _require_history_sufficient(
    snapshots: list[_CachedStockSnapshot],
    strategy_instances: list[Any],
    insufficient_count: int,
) -> None:
    if snapshots and insufficient_count == len(snapshots):
        required_bars = max((s.get_lookback_bars() for s in strategy_instances), default=1)
        max_avail = max((len(s.tradable_df) for s in snapshots), default=0)
        raise ReplayValidationError(
            f"原快照有效历史长度不足：当前参数/策略需要至少 {required_bars} 根有效日线，"
            f"但快照最多仅包含 {max_avail} 根。请新建完整 Run 重新拉取更长历史数据。"
        )


def get_run_diagnostics(
    run_dir: str | Path,
    *,
    task_name: Optional[str] = None,
    expected_run_id: Optional[str] = None,
) -> dict[str, Any]:
    """Return filter funnel diagnostics for a finished run, backfilling from snapshots if absent."""
    run_desc = load_run_descriptor(run_dir, expected_run_id=expected_run_id)
    task = _select_task(run_desc, task_name)
    cov_summary = dict(task.coverage.get("summary") or {})
    diagnostics = cov_summary.get("diagnostics")

    if not diagnostics:
        snapshots = _SNAPSHOT_CACHE.get_or_load(run_desc, task)
        with IndicatorFactory.override(task.indicator_params):
            strat_instances = [get_strategy_class(sid)() for sid in task.strategy_ids]
            sim_res, insufficient = _evaluate_snapshots_with_funnel(
                snapshots, task, strat_instances
            )
            _require_history_sufficient(snapshots, strat_instances, insufficient)
            diagnostics = sim_res.diagnostics

    _, used_params, _ = _build_effective_indicator_params(
        task.strategy_ids, task.indicator_params, {}
    )
    return json_value(
        {
            "source_run_id": run_desc.run_id,
            "run_type": run_desc.run_type,
            "task_name": task.name,
            "available_tasks": [t.name for t in run_desc.tasks],
            "as_of": task.as_of,
            "adjust": task.adjust,
            "replayed_from": run_desc.manifest.get("config", {}).get("replayed_from")
            or run_desc.summary.get("replayed_from"),
            "strategies": task.strategy_ids,
            "indicator_params": used_params,
            "summary": cov_summary,
            "diagnostics": diagnostics,
        }
    )


def simulate_run(
    run_dir: str | Path,
    *,
    task_name: Optional[str] = None,
    strategies: Optional[List[str]] = None,
    indicator_params: Optional[Dict[str, Any]] = None,
    expected_run_id: Optional[str] = None,
) -> dict[str, Any]:
    """Read-only parameter/strategy what-if simulation using verified run snapshots."""
    started = time.perf_counter()
    overrides = coerce_indicator_param_overrides(indicator_params)
    run_desc = load_run_descriptor(run_dir, expected_run_id=expected_run_id)
    task = _select_task(run_desc, task_name)

    target_strategies = list(strategies) if strategies is not None else list(task.strategy_ids)
    if not target_strategies:
        raise ReplayValidationError("At least one strategy must be selected")

    # Compute baseline (fast path from coverage if present, else backfill)
    baseline_info = get_run_diagnostics(
        run_dir, task_name=task.name, expected_run_id=expected_run_id
    )
    snapshots = _SNAPSHOT_CACHE.get_or_load(run_desc, task)
    strat_instances, effective_params, changed_params = _build_effective_indicator_params(
        target_strategies, task.indicator_params, overrides
    )
    with IndicatorFactory.override(effective_params):
        sim_results, insufficient_count = _evaluate_snapshots_with_funnel(
            snapshots, task, strat_instances
        )
    _require_history_sufficient(snapshots, strat_instances, insufficient_count)

    sim_summary = sim_results.summary
    elapsed_ms = int(round((time.perf_counter() - started) * 1000))
    buy_count = sum(1 for item in sim_results if item.buy_signals > 0)
    sell_count = sum(1 for item in sim_results if item.sell_signals > 0)

    return json_value(
        {
            "source_run_id": run_desc.run_id,
            "run_type": run_desc.run_type,
            "task_name": task.name,
            "available_tasks": [t.name for t in run_desc.tasks],
            "as_of": task.as_of,
            "adjust": task.adjust,
            "baseline": {
                "strategies": baseline_info["strategies"],
                "indicator_params": baseline_info["indicator_params"],
                "signal_count": int(baseline_info["summary"].get("signal", 0)),
                "analyzed": int(baseline_info["summary"].get("analyzed", 0)),
                "total": int(baseline_info["summary"].get("total", len(task.items))),
                "diagnostics": baseline_info["diagnostics"],
            },
            "simulated": {
                "strategies": target_strategies,
                "indicator_params": effective_params,
                "changed_params": changed_params,
                "signal_count": len(sim_results),
                "buy_signal_count": buy_count,
                "sell_signal_count": sell_count,
                "summary": sim_summary,
                "diagnostics": sim_results.diagnostics,
                "signals": [item.to_dict() for item in sim_results],
                "duration_ms": elapsed_ms,
            },
        }
    )


def validate_replay_request(
    source_run_dir: str | Path,
    *,
    task_name: Optional[str] = None,
    strategies: Optional[List[str]] = None,
    indicator_params: Optional[Dict[str, Any]] = None,
    expected_run_id: Optional[str] = None,
    enforce_current_adjust: bool = True,
) -> dict[str, Any]:
    """Verify snapshots, overrides, adjust compatibility, and history length."""
    overrides = coerce_indicator_param_overrides(indicator_params)
    run_desc = load_run_descriptor(source_run_dir, expected_run_id=expected_run_id)
    if task_name:
        _select_task(run_desc, task_name)

    current_adjust = ConfigLoader().get_adjust()
    tasks_to_check = run_desc.tasks
    if strategies is not None and len(strategies) == 0:
        raise ReplayValidationError("At least one strategy must be selected")

    effective_strategies_out: list[str] = []
    for task in tasks_to_check:
        if enforce_current_adjust and task.adjust != current_adjust:
            raise ReplayValidationError(
                f"复权口径不一致：原快照为 '{task.adjust}'，当前配置为 '{current_adjust}'。"
                "请切换回一致的复权配置或新建完整 Run 重新拉取。"
            )
        apply_strats = (
            list(strategies)
            if strategies is not None
            and (task_name is None or task.name == task_name or task.artifact_stem == task_name)
            else list(task.strategy_ids)
        )
        if not effective_strategies_out:
            effective_strategies_out = apply_strats
        snapshots = _SNAPSHOT_CACHE.get_or_load(run_desc, task)
        strat_instances, effective_params, _ = _build_effective_indicator_params(
            apply_strats, task.indicator_params, overrides
        )
        required_bars = max((s.get_lookback_bars() for s in strat_instances), default=1)
        max_avail = max((len(s.tradable_df) for s in snapshots), default=0)
        if max_avail < required_bars:
            raise ReplayValidationError(
                f"原快照有效历史长度不足（任务 {task.name}）：需要 {required_bars} 根有效日线，"
                f"快照最多仅 {max_avail} 根。请新建完整 Run 重新拉取。"
            )

    return {
        "source_run_id": run_desc.run_id,
        "run_type": run_desc.run_type,
        "effective_strategies": effective_strategies_out,
        "indicator_overrides": overrides,
    }


def _copy_verified_snapshots(
    run_desc: _RunDescriptor,
    task: _TaskDescriptor,
    snapshots: list[_CachedStockSnapshot],
    dest_root: Path,
    dest_snapshot_dir: Path,
) -> None:
    dest_snapshot_dir.mkdir(parents=True, exist_ok=True)
    for snap in snapshots:
        src = run_desc.run_dir / snap.snapshot_rel_path
        content = src.read_bytes()
        expected_sha = snap.outcome.get("snapshot_sha256")
        if expected_sha and hashlib.sha256(content).hexdigest() != expected_sha:
            raise ReplayValidationError(f"Snapshot digest mismatch for {snap.code}")
        dest = dest_snapshot_dir / f"{safe_name(snap.code)}.json"
        atomic_text(dest, content.decode("utf-8"), register=True)


def replay_run_to_directory(
    source_run_dir: str | Path,
    destination_dir: str | Path,
    *,
    task_name: Optional[str] = None,
    strategies: Optional[List[str]] = None,
    indicator_params: Optional[Dict[str, Any]] = None,
    expected_run_id: Optional[str] = None,
    on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    enforce_current_adjust: bool = True,
) -> dict[str, Any]:
    """Replay a run offline into `destination_dir` from verified snapshots."""
    overrides = coerce_indicator_param_overrides(indicator_params)
    run_desc = load_run_descriptor(source_run_dir, expected_run_id=expected_run_id)
    if task_name:
        _select_task(run_desc, task_name)
    if strategies is not None and not strategies:
        raise ReplayValidationError("At least one strategy must be selected")

    dest_root = Path(destination_dir).resolve()
    current_adjust = ConfigLoader().get_adjust()
    storage = Storage()
    reporter = MarkdownReporter()
    date_str = datetime.now().strftime("%Y-%m-%d")

    task_snapshots: list[tuple[_TaskDescriptor, list[_CachedStockSnapshot], list[str]]] = []
    for task in run_desc.tasks:
        if enforce_current_adjust and task.adjust != current_adjust:
            raise ReplayValidationError(
                f"复权口径不一致：原快照为 '{task.adjust}'，当前配置为 '{current_adjust}'。"
            )
        apply_strats = (
            list(strategies)
            if strategies is not None
            and (task_name is None or task.name == task_name or task.artifact_stem == task_name)
            else list(task.strategy_ids)
        )
        snaps = _load_verified_task_snapshots(run_desc.run_dir, task)
        task_snapshots.append((task, snaps, apply_strats))

    total_snaps = sum(len(snaps) for _, snaps, _ in task_snapshots)
    offset = 0

    if run_desc.run_type == "watchlist_run":
        task, snaps, apply_strats = task_snapshots[0]
        strat_instances, effective_params, _ = _build_effective_indicator_params(
            apply_strats, task.indicator_params, overrides
        )
        wl = Watchlist(
            name=task.name,
            items=[s.item for s in snaps],
        )
        # Preserve original item list (including non-analyzed items) for report counts.
        if task.items:
            wl = Watchlist(
                name=task.name,
                items=[WatchlistItem.from_dict(it) for it in task.items if isinstance(it, dict)],
            )
        job = ExecutionJob(
            task.artifact_stem,
            wl.items,
            strat_instances,
            str(dest_root),
            compute_days_back(strat_instances, task.days_back),
            as_of=task.as_of,
            adjust=task.adjust,
        )
        _copy_verified_snapshots(run_desc, task, snaps, dest_root, job.snapshot_dir)

        exec_inst = Executor()
        with IndicatorFactory.override(effective_params):
            identity = exec_inst.execution_identity(job)
            atomic_json(
                job.result_path("context"),
                {
                    "as_of": task.as_of,
                    "end_date": task.context.get("end_date"),
                    "task": job.name,
                    "replayed_from": run_desc.run_id,
                    "indicator_overrides": overrides,
                    "execution": identity,
                },
            )
            results, insufficient_count = _evaluate_snapshots_with_funnel(
                snaps,
                task,
                strat_instances,
                executor=exec_inst,
                on_progress=on_progress,
                progress_offset=offset,
                progress_total=total_snaps,
                dest_snapshot_dir=job.snapshot_dir,
            )
            _require_history_sufficient(snaps, strat_instances, insufficient_count)

        results.replayed_from = run_desc.run_id
        storage.save_results(job.result_path("results"), results)
        storage.save_coverage(job.result_path("coverage"), results)
        summary = dict(results.summary)
        if overrides:
            summary["indicator_overrides"] = overrides
        report_path = reporter.generate(
            job.name, strat_instances, results, wl, str(dest_root), date_str
        )
        atomic_json(dest_root / "Run_Summary.json", summary)
        if results.diagnostics:
            import logging
            logging.getLogger(__name__).info("%s", format_funnel_log(results.diagnostics))
        return {
            "status": summary["status"],
            "signal_count": len(results),
            "report_path": report_path,
            "summary": summary,
        }

    # task_run
    combined = ScanResults(as_of=run_desc.summary.get("as_of"))
    task_runs: list[tuple[str, ScanResults, Watchlist, list[Any]]] = []
    task_directories: dict[str, str] = {}
    task_diagnostics: dict[str, Any] = {}
    exec_inst = Executor()

    for idx, (task, snaps, apply_strats) in enumerate(task_snapshots, start=1):
        strat_instances, effective_params, _ = _build_effective_indicator_params(
            apply_strats, task.indicator_params, overrides
        )
        wl = Watchlist(
            name=task.name,
            items=(
                [WatchlistItem.from_dict(it) for it in task.items if isinstance(it, dict)]
                if task.items
                else [s.item for s in snaps]
            ),
        )
        job = ExecutionJob(
            task.name,
            wl.items,
            strat_instances,
            str(dest_root),
            compute_days_back(strat_instances, task.days_back),
            as_of=task.as_of,
            adjust=task.adjust,
            task_number=idx,
        )
        _copy_verified_snapshots(run_desc, task, snaps, dest_root, job.snapshot_dir)
        with IndicatorFactory.override(effective_params):
            identity = exec_inst.execution_identity(job)
            atomic_json(
                job.result_path("context"),
                {
                    "as_of": task.as_of,
                    "end_date": task.context.get("end_date"),
                    "task": job.name,
                    "replayed_from": run_desc.run_id,
                    "indicator_overrides": overrides,
                    "execution": identity,
                },
            )
            results, insufficient_count = _evaluate_snapshots_with_funnel(
                snaps,
                task,
                strat_instances,
                executor=exec_inst,
                on_progress=on_progress,
                progress_offset=offset,
                progress_total=total_snaps,
                dest_snapshot_dir=job.snapshot_dir,
            )
            _require_history_sufficient(snaps, strat_instances, insufficient_count)

        offset += len(snaps)
        storage.save_results(job.result_path("results"), results)
        storage.save_coverage(job.result_path("coverage"), results)
        reporter.generate(
            task.name, strat_instances, results, wl, str(job.artifact_dir), date_str,
            file_stem="report",
        )
        combined.extend(results)
        combined.outcomes.extend(results.outcomes)
        task_runs.append((task.name, results, wl, strat_instances))
        task_directories[task.name] = job.artifact_dir.relative_to(dest_root).as_posix()
        if results.diagnostics:
            task_diagnostics[task.name] = results.diagnostics

    summary = dict(combined.summary)
    summary.update(
        tasks_requested=len(task_snapshots),
        tasks_completed=len(task_runs),
        task_errors=[],
        as_of=(
            run_desc.summary.get("as_of")
            or (task_snapshots[0][0].as_of if task_snapshots else None)
        ),
        task_directories=task_directories,
        replayed_from=run_desc.run_id,
    )
    if overrides:
        summary["indicator_overrides"] = overrides
    if task_diagnostics:
        summary["task_diagnostics"] = task_diagnostics
    storage.save_results(dest_root / "Combined_Results.json", combined)
    atomic_json(dest_root / "Run_Summary.json", summary)
    report_path = reporter.generate_combined(date_str, task_runs, str(dest_root), summary=summary)
    return {
        "status": summary["status"],
        "signal_count": len(combined),
        "report_path": report_path,
        "summary": summary,
    }
