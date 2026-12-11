"""Strategy filter funnel diagnostics and formatters."""

from __future__ import annotations

from typing import Any, List, Optional

from quantflow.artifacts import json_value


def strategy_id_for(strategy: Any) -> Optional[str]:
    """Return the registry ID for a strategy instance or class, if registered."""
    from quantflow.orchestration.registry import STRATEGY_REGISTRY

    target_cls = strategy if isinstance(strategy, type) else type(strategy)
    for sid, cls in STRATEGY_REGISTRY.items():
        if cls is target_cls:
            return sid
    return None


class StrategyFunnelCollector:
    """Aggregate per-condition pass counts, leave-one-out gain, and near misses."""

    def __init__(self, strategy: Any, *, max_near_misses: int = 10):
        self.strategy_name: str = getattr(strategy, "name", type(strategy).__name__)
        self.strategy_id: Optional[str] = strategy_id_for(strategy)
        self.signal_type: str = getattr(strategy, "signal_type", "buy")
        self.max_near_misses = max_near_misses
        self.analyzed = 0
        self.matched = 0
        self._steps_meta: list[tuple[str, str]] = []
        self._seq_passed: list[int] = []
        self._ind_passed: list[int] = []
        self._loo_signals: list[int] = []
        self._near_misses: list[tuple[int, str, dict[str, str]]] = []
        self._near_miss_total = 0

    def _ensure_steps(self, steps: list[dict[str, Any]]) -> None:
        if self._steps_meta:
            return
        self._steps_meta = [(str(s["id"]), str(s["label"])) for s in steps]
        n = len(self._steps_meta)
        self._seq_passed = [0] * n
        self._ind_passed = [0] * n
        self._loo_signals = [0] * n

    def record(
        self,
        code: str,
        name: str,
        matched: bool,
        steps: Optional[List[dict[str, Any]]],
    ) -> None:
        """Record one analyzed stock's step evaluation for this strategy."""
        effective_steps = list(steps or [])
        if not effective_steps:
            effective_steps = [
                {
                    "id": "signal",
                    "label": "策略触发",
                    "passed": bool(matched),
                    "detail": "",
                }
            ]
        self._ensure_steps(effective_steps)
        self.analyzed += 1
        if matched:
            self.matched += 1

        flags = [bool(s.get("passed", False)) for s in effective_steps]
        seq_ok = True
        failed_indices: list[int] = []
        for idx, ok in enumerate(flags):
            if ok:
                self._ind_passed[idx] += 1
            else:
                failed_indices.append(idx)
            seq_ok = seq_ok and ok
            if seq_ok:
                self._seq_passed[idx] += 1

        fail_count = len(failed_indices)
        if fail_count == 0:
            for idx in range(len(flags)):
                self._loo_signals[idx] += 1
        elif fail_count == 1:
            miss_idx = failed_indices[0]
            self._loo_signals[miss_idx] += 1
            if len(flags) > 1:
                self._near_miss_total += 1
                missed = effective_steps[miss_idx]
                entry = {
                    "code": str(code),
                    "name": str(name or ""),
                    "failed_step_id": str(missed.get("id", "")),
                    "failed_step_label": str(missed.get("label", "")),
                    "failed_detail": str(missed.get("detail", "")),
                }
                self._near_misses.append((miss_idx, str(code), entry))

    def to_dict(self) -> dict[str, Any]:
        steps_out: list[dict[str, Any]] = []
        prev = self.analyzed
        for idx, (step_id, label) in enumerate(self._steps_meta):
            seq = self._seq_passed[idx]
            dropped = max(0, prev - seq)
            prev = seq
            ind = self._ind_passed[idx]
            loo = self._loo_signals[idx]
            steps_out.append(
                {
                    "id": step_id,
                    "label": label,
                    "sequential_passed": seq,
                    "sequential_dropped": dropped,
                    "independent_passed": ind,
                    "independent_rate": round(ind / self.analyzed, 6) if self.analyzed else 0.0,
                    "leave_one_out_signals": loo,
                    "leave_one_out_gain": max(0, loo - self.matched),
                }
            )
        sorted_misses = sorted(self._near_misses, key=lambda item: (item[0], item[1]))
        near_misses = [entry for _, _, entry in sorted_misses[: self.max_near_misses]]
        return json_value(
            {
                "strategy": self.strategy_name,
                "strategy_id": self.strategy_id,
                "signal_type": self.signal_type,
                "analyzed": self.analyzed,
                "matched": self.matched,
                "steps": steps_out,
                "near_misses": near_misses,
                "near_miss_total": self._near_miss_total,
            }
        )


def format_funnel_log(diagnostics: list[dict[str, Any]]) -> str:
    """Format strategy funnel diagnostics into a compact log summary."""
    lines: list[str] = []
    for diag in diagnostics:
        analyzed = int(diag.get("analyzed", 0))
        matched = int(diag.get("matched", 0))
        lines.append(
            f"[Funnel] {diag.get('strategy')} (analyzed={analyzed}, matched={matched}):"
        )
        for idx, step in enumerate(diag.get("steps", []), start=1):
            rate = float(step.get("independent_rate", 0.0)) * 100.0
            lines.append(
                f"  {idx}. {step.get('label')}: seq={step.get('sequential_passed', 0)} "
                f"(-{step.get('sequential_dropped', 0)}) | "
                f"indep={step.get('independent_passed', 0)}/{analyzed} ({rate:.1f}%) | "
                f"LOO={step.get('leave_one_out_signals', 0)} (+{step.get('leave_one_out_gain', 0)})"
            )
    return "\n".join(lines)


def format_funnel_markdown(diagnostics: list[dict[str, Any]]) -> list[str]:
    """Render strategy funnel diagnostics as Markdown sections."""
    if not diagnostics:
        return []
    lines: list[str] = ["", "## Filter Funnel Diagnostics"]
    for diag in diagnostics:
        analyzed = int(diag.get("analyzed", 0))
        matched = int(diag.get("matched", 0))
        lines.append(
            f"### {diag.get('strategy')} (Analyzed: {analyzed}, Matched: {matched})"
        )
        steps = diag.get("steps", [])
        if steps:
            lines.append(
                "| Step | Sequential Passed | Dropped | Independent Pass | Leave-One-Out (+Gain) |"
            )
            lines.append("|---|---|---|---|---|")
            for idx, step in enumerate(steps, start=1):
                rate = float(step.get("independent_rate", 0.0)) * 100.0
                ind = int(step.get("independent_passed", 0))
                loo = int(step.get("leave_one_out_signals", 0))
                gain = int(step.get("leave_one_out_gain", 0))
                lines.append(
                    f"| {idx}. {step.get('label')} | {step.get('sequential_passed', 0)} | "
                    f"-{step.get('sequential_dropped', 0)} | {ind}/{analyzed} ({rate:.1f}%) | "
                    f"{loo} (+{gain}) |"
                )
        near_misses = diag.get("near_misses", [])
        total_misses = int(diag.get("near_miss_total", len(near_misses)))
        if near_misses:
            lines.append(
                f"\n**Near-Miss Candidates (failed only 1 condition: {total_misses})**:"
            )
            for item in near_misses:
                name_part = f" ({item['name']})" if item.get("name") else ""
                detail_part = f" — `{item['failed_detail']}`" if item.get("failed_detail") else ""
                lines.append(
                    f"- `{item['code']}`{name_part}: "
                    f"failed **{item['failed_step_label']}**{detail_part}"
                )
    return lines
