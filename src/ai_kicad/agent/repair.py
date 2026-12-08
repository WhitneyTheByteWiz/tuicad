"""Repair loop: propose, apply, check, re-plan until DRC is clean.

This is the agentic cycle the whole substrate exists for - the planner
proposes, KiCad validates, DRC judges, and the planner repairs against the
findings. It stops on the first clean design, or fails loudly at the round
cap rather than shipping something dirty.
"""

from __future__ import annotations

from typing import Callable, Sequence

from ai_kicad.agent.loop import DesignPlanner, DesignResult, run_design_loop
from ai_kicad.design.apply import ProjectHandle, apply_ops
from ai_kicad.design.drc import DRCReport, canExport, run_drc
from ai_kicad.design.ops import DesignOp, UserIntent

DrcFn = Callable[[ProjectHandle], DRCReport]


def design_with_repair(
    intent: UserIntent,
    project: ProjectHandle,
    planner: DesignPlanner,
    *,
    drc: DrcFn = run_drc,
    max_rounds: int = 5,
) -> DesignResult:
    """Plan, apply, and repair until DRC is clean; raise if it never is.

    An invalid plan (a missing footprint library, a net declared too late)
    validates before any mutation, so its error is fed back to the planner
    like a DRC finding: the round is spent fixing the plan, not crashing
    the build.
    """
    repair = getattr(planner, "repair", None)
    ops: Sequence[DesignOp] = tuple(planner.plan(intent))
    for round_number in range(1, max_rounds + 1):
        try:
            applied = apply_ops(project, ops)
        except (TypeError, ValueError) as exc:
            # apply_ops rejects the whole plan atomically - nothing was
            # mutated, so a corrected retry is safe.
            if repair is None or round_number == max_rounds:
                raise
            ops = tuple(
                repair(
                    intent,
                    ops,
                    DRCReport(
                        violations=({"type": "invalid_plan", "message": str(exc)},),
                    ),
                )
            )
            continue
        report = drc(project)
        if canExport(report):
            return DesignResult(intent=intent, ops=tuple(ops), applied=applied)
        if repair is None or round_number == max_rounds:
            break
        ops = tuple(repair(intent, ops, report))
    raise RuntimeError(
        f"DRC did not converge after {max_rounds} rounds: "
        f"{len(report.violations)} violations, "
        f"{len(report.unconnected_items)} unconnected, "
        f"{len(report.schematic_parity)} parity issues"
    )


__all__ = ["design_with_repair"]
