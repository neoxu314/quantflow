"""Library API endpoints for QuantFlow web UI (Phase 1).

Provides endpoints to expose registered strategies and available indicators.
"""
from __future__ import annotations

import inspect
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import APIRouter, HTTPException

# Router for API endpoints under /api/library
router = APIRouter(prefix="/api/library", tags=["Library"])

PROJECT_ROOT: Path = Path(__file__).resolve().parents[4]
INDICATORS_YAML: Path = PROJECT_ROOT / "config" / "indicators.yaml"
STRATEGY_NOTES_DIR: Path = PROJECT_ROOT / "docs" / "strategy_notes"

_OPEN_TODO_RE = re.compile(r"^\s*[-*]\s+\[\s\]\s+", re.MULTILINE)
_DONE_TODO_RE = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.MULTILINE)


def _get_registered_strategy(strategy_id: str):
    """Look up a strategy class by registry ID or raise 404."""
    from quantflow.orchestration.registry import STRATEGY_REGISTRY

    cls = STRATEGY_REGISTRY.get(strategy_id)
    if cls is None:
        raise HTTPException(status_code=404, detail=f"Unknown strategy: {strategy_id}")
    return cls


def _parse_note_stats(content: str) -> Dict[str, Any]:
    """Summarize whether a note is non-empty and how many Markdown todos it tracks."""
    open_count = len(_OPEN_TODO_RE.findall(content))
    done_count = len(_DONE_TODO_RE.findall(content))
    return {
        "has_notes": bool(content.strip()),
        "open_todo_count": open_count,
        "done_todo_count": done_count,
    }


def _note_path_for(strategy_id: str) -> Path:
    return STRATEGY_NOTES_DIR / f"{strategy_id}.md"


def _read_strategy_note(strategy_id: str) -> Dict[str, Any]:
    """Read a strategy's research note file and return content plus summary metadata."""
    note_file = _note_path_for(strategy_id)
    content = ""
    updated_at: Optional[str] = None
    if note_file.is_file():
        content = note_file.read_text(encoding="utf-8")
        mtime = note_file.stat().st_mtime
        updated_at = datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    stats = _parse_note_stats(content)
    return {
        "content": content,
        **stats,
        "updated_at": updated_at,
        "path": f"docs/strategy_notes/{strategy_id}.md",
    }


@router.get("/strategies")
def get_library_strategies():
    """Return detailed info about all registered strategies.

    Each entry contains:
- id: registry key
- name: class name
- type: buy or sell
- description: class docstring (cleandoc)
- min_lookback_days: lookback required by the strategy
- required_indicators: list of indicator names used by the strategy
    """
    try:
        from quantflow.orchestration.registry import STRATEGY_REGISTRY

        result: List[Dict[str, Any]] = []
        for sid, cls in STRATEGY_REGISTRY.items():
            name = cls.__name__
            is_buy = "Buy" in name
            # Use class docstring for description if provided
            description = inspect.cleandoc(cls.__doc__ or "")
            # Instantiate with defaults where possible
            try:
                instance = cls()
            except Exception:
                instance = None

            min_lookback = instance.get_lookback_bars() if instance else 1
            # Gather required indicators (names)
            req_inds: List[str] = []
            if instance:
                for ind in instance.get_required_indicators():
                    try:
                        req_inds.append(ind.name)
                    except Exception:
                        pass

            note_meta = _read_strategy_note(sid)
            result.append({
                "id": sid,
                "name": name,
                "type": "buy" if is_buy else "sell",
                "description": description,
                "min_lookback_days": min_lookback,
                "required_indicators": req_inds,
                "has_notes": note_meta["has_notes"],
                "open_todo_count": note_meta["open_todo_count"],
                "done_todo_count": note_meta["done_todo_count"],
                "notes_updated_at": note_meta["updated_at"],
            })

        return {"strategies": result}
    except ImportError:
        return {"strategies": [], "error": "Strategy registry not available"}


@router.get("/strategies/{strategy_id}/notes")
def get_strategy_notes(strategy_id: str):
    """Return the Markdown research notes and optimization todos for a strategy."""
    cls = _get_registered_strategy(strategy_id)
    note_data = _read_strategy_note(strategy_id)
    return {
        "strategy_id": strategy_id,
        "strategy_name": cls.__name__,
        **note_data,
    }


@router.put("/strategies/{strategy_id}/notes")
def update_strategy_notes(strategy_id: str, payload: Dict[str, Any]):
    """Save or clear Markdown research notes for a registered strategy."""
    cls = _get_registered_strategy(strategy_id)
    content = payload.get("content")
    if not isinstance(content, str):
        raise HTTPException(status_code=400, detail="Note content must be a string")

    normalized = content.replace("\r\n", "\n")
    note_file = _note_path_for(strategy_id)

    try:
        if normalized.strip() == "":
            note_file.unlink(missing_ok=True)
        else:
            STRATEGY_NOTES_DIR.mkdir(parents=True, exist_ok=True)
            note_file.write_text(normalized.rstrip("\n") + "\n", encoding="utf-8")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save strategy notes: {str(e)}")

    note_data = _read_strategy_note(strategy_id)
    return {
        "success": True,
        "strategy_id": strategy_id,
        "strategy_name": cls.__name__,
        **note_data,
    }


@router.get("/indicators")
def get_library_indicators():
    """List all indicators discovered from indicators.__all__ in standard and custom packages."""
    indicators: List[Dict[str, Any]] = []
    seen = set()

    # Load YAML config once per request (if present) for overrides
    config: Dict[str, Any] = {}
    if INDICATORS_YAML.exists():
        with open(INDICATORS_YAML, "r", encoding="utf-8") as f:
            ydata = yaml.safe_load(f) or {}
        if isinstance(ydata, dict) and "indicators" in ydata:
            config = ydata.get("indicators", {})

    # Helper to process a module's indicators
    def process_module(module, category: str):
        nonlocal indicators, seen
        for name in getattr(module, "__all__", []):
            if name in seen:
                continue
            seen.add(name)
            cls = getattr(module, name)
            try:
                inst = cls()
            except Exception:
                # If cannot instantiate with defaults, skip metadata collection
                continue

            # Start with class defaults, then apply YAML overrides if present
            params = getattr(inst, "params", {})
            ind_key = getattr(inst, "name", name)
            ind_config = config.get(ind_key, {})
            if isinstance(ind_config, dict) and isinstance(ind_config.get("params"), dict):
                params = {**params, **ind_config["params"]}
                for k, v in params.items():
                    if hasattr(inst, k):
                        setattr(inst, k, v)

            indicators.append({
                "name": inst.name,
                "category": category,
                "params": params,
                "required_fields": inst.get_required_fields(),
                "output_fields": inst.get_output_fields(),
                "lookback_bars": getattr(inst, "lookback_bars", 0),
            })

    # Import modules lazily to avoid import side-effects on startup
    try:
        from quantflow.indicators import standard as standard_indicators
        from quantflow.indicators import custom as custom_indicators
        process_module(standard_indicators, "standard")
        process_module(custom_indicators, "custom")
    except Exception:
        # If anything goes wrong, return what we have
        pass

    return {"indicators": indicators}


@router.put("/indicators/params")
def update_indicator_params(payload: Dict[str, Any]):
    """Update parameters for a given indicator and persist to YAML.

    Payload: { name: "KDJ", params: { ... } }
    """
    name = payload.get("name")
    params = payload.get("params", {})
    if not name:
        raise HTTPException(status_code=400, detail="Indicator name is required")

    try:
        if INDICATORS_YAML.exists():
            with open(INDICATORS_YAML, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        else:
            data = {"indicators": {}}

        # Ensure nested structure exists
        if "indicators" not in data:
            data = {"indicators": data}
        existing = data["indicators"].get(name, {})
        if isinstance(existing, dict):
            existing["params"] = params
            data["indicators"][name] = existing
        else:
            data["indicators"][name] = {"enabled": True, "params": params}
        with open(INDICATORS_YAML, "w", encoding="utf-8") as f:
            yaml.dump(data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
        # Invalidate IndicatorFactory cache lazily to reflect new overrides
        from quantflow.indicators.factory import IndicatorFactory
        IndicatorFactory._config = None
        IndicatorFactory._class_map.clear()
        return {"success": True, "message": "指标参数已更新"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update indicator params: {str(e)}")
