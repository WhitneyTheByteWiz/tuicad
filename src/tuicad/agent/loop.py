"""Agent design loop: user intent -> design ops -> applied KiCad mutation.

The planner owns every circuit-design decision (topology, parts, values,
placement, routing). The loop only sequences planning and application; it does
not save the project, leaving persistence and the approval gate to callers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from tuicad.design.apply import AppliedDesign, ProjectHandle, apply_ops
from tuicad.design.ops import DesignOp, UserIntent


class DesignPlanner(Protocol):
    """Turns plain-English intent into design operations.

    The interface this repo is built around: a terminal AI (or any agent
    driving the pipeline, see the tuicad skill) implements this by deciding
    the design and emitting ops; the shipped deterministic board classes are
    another implementation, and tests substitute their own. The protocol
    deliberately receives only the intent, so the designer decides the
    circuit content, never this loop.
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
