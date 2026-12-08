"""Tests for the intent -> design ops -> applied mutation loop."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from tuicad.agent.loop import DesignResult, run_design_loop
from tuicad.design.apply import AppliedDesign
from tuicad.design.ops import AddNet, SetBoardOutline, UserIntent


class FakeProject:
    """Minimal project handle that records applied mutations."""

    def __init__(self) -> None:
        self.outline: dict | None = None
        self.nets: list[str] = []

    def set_board_outline(
        self,
        *,
        origin: tuple[float, float],
        width: float,
        height: float,
        line_width: float,
    ) -> None:
        self.outline = {
            "origin": origin,
            "width": width,
            "height": height,
            "line_width": line_width,
        }

    def add_net(self, *, name: str) -> None:
        self.nets.append(name)

    def place_component(self, **kwargs: object) -> None:
        raise AssertionError("not used by this test")

    def add_track(self, **kwargs: object) -> None:
        raise AssertionError("not used by this test")

    def add_via(self, **kwargs: object) -> None:
        raise AssertionError("not used by this test")


class FakePlanner:
    """Stands in for the agent design step: decides design ops from intent."""

    def __init__(self, ops: list) -> None:
        self._ops = ops
        self.calls: list[UserIntent] = []

    def plan(self, intent: UserIntent) -> list:
        self.calls.append(intent)
        return self._ops


class DesignLoopTests(unittest.TestCase):
    def test_intent_produces_design_ops_and_applies_them(self) -> None:
        intent = UserIntent(
            "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in, two mounting holes"
        )
        ops = [
            SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
            AddNet("VCC"),
        ]
        planner = FakePlanner(ops)
        project = FakeProject()

        result = run_design_loop(intent, project, planner)

        # The planner is the only source of design decisions, and it receives
        # the user's plain-English intent verbatim.
        self.assertEqual(planner.calls, [intent])
        self.assertEqual(
            project.outline,
            {
                "origin": (50.0, 50.0),
                "width": 40.0,
                "height": 30.0,
                "line_width": 0.1,
            },
        )
        self.assertEqual(project.nets, ["VCC"])
        self.assertEqual(
            result,
            DesignResult(
                intent=intent,
                ops=tuple(ops),
                applied=AppliedDesign(
                    operations=2,
                    nets=("VCC",),
                    components=(),
                    tracks=0,
                    vias=0,
                ),
            ),
        )

    def test_loop_rejects_empty_plan(self) -> None:
        with self.assertRaisesRegex(ValueError, "no design operations"):
            run_design_loop(
                UserIntent("An empty board"),
                FakeProject(),
                FakePlanner([]),
            )


if __name__ == "__main__":
    unittest.main()
