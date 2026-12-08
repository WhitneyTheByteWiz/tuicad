"""Agent design loop: user intent -> design ops -> applied KiCad mutation.

The planner owns every circuit-design decision (topology, parts, values,
placement, routing). The loop only sequences planning and application; it does
not save the project, leaving persistence and the approval gate to callers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from ai_kicad.design.apply import AppliedDesign, ProjectHandle, apply_ops
from ai_kicad.design.ops import DesignOp, UserIntent


class DesignPlanner(Protocol):
    """Turns plain-English intent into design operations.

    Production implementations call an LLM; tests substitute a deterministic
    planner. The protocol deliberately receives only the intent, so the agent
    (not the user) decides the circuit content.
    """

    def plan(self, intent: UserIntent) -> Sequence[DesignOp]: ...


@dataclass(frozen=True)
class DesignResult:
    """The plan produced from intent and the mutation it caused."""

    intent: UserIntent
    ops: tuple[DesignOp, ...]
    applied: AppliedDesign


def run_design_loop(
    intent: UserIntent,
    project: ProjectHandle,
    planner: DesignPlanner,
) -> DesignResult:
    """Plan a design from ``intent`` and apply it to ``project``.

    Raises ``ValueError`` if the planner produces no operations and propagates
    any validation error from :func:`apply_ops` without partially mutating the
    project.
    """
    ops = tuple(planner.plan(intent))
    if not ops:
        raise ValueError("planner produced no design operations for the intent")
    applied = apply_ops(project, ops)
    return DesignResult(intent=intent, ops=ops, applied=applied)


__all__ = ["DesignPlanner", "DesignResult", "run_design_loop"]
