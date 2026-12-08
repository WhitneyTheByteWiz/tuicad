"""Tests for the LLM planner and the DRC repair loop.

The network driver is a plain function, so these tests substitute a
deterministic one - no API calls, no keys, no flakiness.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ai_kicad.agent.llm import LLMPlanner, _sse_content, parse_ops
from ai_kicad.agent.repair import design_with_repair
from ai_kicad.design.drc import DRCReport
from ai_kicad.design.ops import UserIntent

INTENT = UserIntent("USB-powered 555-timer LED flasher, 4 LEDs, USB-C in")

DIRTY_PLAN = {
    "ops": [
        {"op": "set_board_outline", "origin": [20, 20], "width": 110, "height": 75},
        {"op": "add_net", "name": "/VCC"},
        {"op": "add_net", "name": "/GND"},
        {
            "op": "add_track",
            "net": "/VCC",
            "start": [25.0, 55.0],
            "end": [85.0, 55.0],
            "layer": "F.Cu",
        },
        {
            "op": "add_track",
            "net": "/GND",
            "start": [70.0, 50.0],
            "end": [70.0, 60.0],
            "layer": "F.Cu",
        },
    ]
}

INVALID_PLAN = {
    "ops": [
        {"op": "set_board_outline", "origin": [20, 20], "width": 110, "height": 75},
        {"op": "add_track", "net": "/LATE", "start": [25.0, 55.0], "end": [85.0, 55.0]},
    ]
}

CLEAN_PLAN = {
    "ops": [
        {"op": "set_board_outline", "origin": [20, 20], "width": 110, "height": 75},
        {"op": "add_net", "name": "/VCC"},
        {"op": "add_net", "name": "/GND"},
        {
            "op": "add_track",
            "net": "/VCC",
            "start": [25.0, 55.0],
            "end": [85.0, 55.0],
            "layer": "F.Cu",
        },
        {"op": "add_via", "net": "/GND", "position": [25.0, 55.0]},
        {
            "op": "add_track",
            "net": "/GND",
            "start": [25.0, 55.0],
            "end": [70.0, 55.0],
            "layer": "B.Cu",
        },
        {
            "op": "add_track",
            "net": "/GND",
            "start": [70.0, 55.0],
            "end": [70.0, 60.0],
            "layer": "B.Cu",
        },
    ]
}


class RecordingComplete:
    """A stand-in chat driver that records the conversation it sees."""

    def __init__(self, answers: list[str]) -> None:
        self._answers = list(answers)
        self.calls: list[list[dict]] = []

    def __call__(self, messages: list[dict]) -> str:
        self.calls.append([dict(m) for m in messages])
        return self._answers.pop(0)


class FakeProject:
    """A handle that records applied mutations (the apply layer enforces
    ordering and validation; this records what reached it)."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def save(self) -> None:  # pragma: no cover - not exercised here
        pass

    def set_board_outline(self, *, origin, width, height, line_width) -> None:
        self.calls.append(("outline", origin, width, height))

    def add_net(self, *, name: str) -> None:
        self.calls.append(("net", name))

    def add_track(self, *, net, start, end, layer, width) -> None:
        self.calls.append(("track", net, start, end, layer))

    def add_via(self, *, net, position, diameter, drill, layers) -> None:
        self.calls.append(("via", net, position))

    def place_component(self, *, reference, value, footprint, position,
                        rotation, layer, pad_nets) -> None:
        self.calls.append(("place", reference, footprint, position, pad_nets))


class ParseOpsTests(unittest.TestCase):
    def test_parse_ops_builds_every_operation_kind(self) -> None:
        ops = parse_ops(json.dumps({
            "ops": [
                {"op": "set_board_outline", "origin": [0, 0], "width": 10, "height": 10},
                {"op": "add_net", "name": "/A"},
                {"op": "add_track", "net": "/A", "start": [0, 0], "end": [1, 1]},
                {"op": "add_via", "net": "/A", "position": [1, 1]},
                {"op": "place_component", "reference": "R1", "value": "1k",
                 "footprint": "Resistor_SMD:R_0805_2012Metric",
                 "position": [5, 5], "pad_nets": {"1": "/A"}},
            ]
        }))
        kinds = [type(op).__name__ for op in ops]
        self.assertEqual(
            kinds,
            ["SetBoardOutline", "AddNet", "AddTrack", "AddVia", "PlaceComponent"],
        )
        self.assertEqual(ops[1].name, "/A")

    def test_parse_ops_tolerates_fences_prose_and_key_spellings(self) -> None:
        fenced = "```json\n" + json.dumps(CLEAN_PLAN)[:0] + json.dumps({
            "ops": [
                {"operation": "add_net", "name": "/A"},
                {"kind": "add_net", "name": "/B"},
            ]
        }) + "\n```"
        self.assertEqual([o.name for o in parse_ops(fenced)], ["/A", "/B"])
        prose = "Here is the plan you asked for:\n" + json.dumps({
            "ops": [{"op": "add_net", "name": "/C"}]
        })
        self.assertEqual([o.name for o in parse_ops(prose)], ["/C"])

    def test_parse_ops_error_names_the_offending_entry(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown op 'teleport'"):
            parse_ops(json.dumps({"ops": [{"op": "teleport"}]}))
        with self.assertRaisesRegex(ValueError, "no JSON object"):
            parse_ops("the plan is: build a board")

    def test_parse_ops_rejects_non_json_and_empty_plans(self) -> None:
        with self.assertRaisesRegex(ValueError, "no JSON object"):
            parse_ops("sure! here is the plan")
        with self.assertRaisesRegex(ValueError, "no ops list"):
            parse_ops(json.dumps({"ops": []}))
        with self.assertRaisesRegex(ValueError, "unknown op"):
            parse_ops(json.dumps({"ops": [{"op": "teleport"}]}))


class LLMPlannerTests(unittest.TestCase):
    def test_plan_returns_ops_and_keeps_conversation(self) -> None:
        driver = RecordingComplete([json.dumps(DIRTY_PLAN)])
        planner = LLMPlanner(driver)

        ops = planner.plan(INTENT)

        self.assertEqual(len(ops), 5)
        self.assertEqual(driver.calls[0][0]["role"], "system")
        self.assertEqual(driver.calls[0][-1]["content"], INTENT.description)
        self.assertEqual(driver.calls[0][-1]["role"], "user")

    def test_repair_feeds_findings_back_verbatim(self) -> None:
        driver = RecordingComplete([json.dumps(DIRTY_PLAN), json.dumps(CLEAN_PLAN)])
        planner = LLMPlanner(driver)
        planner.plan(INTENT)

        report = DRCReport(
            violations=({"type": "shorting_items"},),
            unconnected_items=(),
            schematic_parity=(),
        )
        ops = planner.repair(INTENT, [], report)

        self.assertEqual(len(ops), 7)
        feedback = driver.calls[-1][-1]["content"]
        self.assertIn("shorting_items", feedback)
        self.assertIn("Answer with the full corrected plan only.", feedback)


class RepairLoopTests(unittest.TestCase):
    def _planner(self, answers):
        return LLMPlanner(RecordingComplete(answers))

    def test_repair_loop_converges_on_clean_design(self) -> None:
        planner = self._planner([json.dumps(DIRTY_PLAN), json.dumps(CLEAN_PLAN)])
        reports = [
            DRCReport(violations=({"type": "shorting_items"},)),
            DRCReport(),
        ]
        drc_calls = []

        def stub_drc(project):
            drc_calls.append(project)
            return reports.pop(0)

        project = FakeProject()
        result = design_with_repair(INTENT, project, planner, drc=stub_drc)

        self.assertEqual(len(result.ops), 7)
        self.assertEqual(len(drc_calls), 2)

    def test_repair_loop_fails_loudly_at_the_round_cap(self) -> None:
        answers = [json.dumps(DIRTY_PLAN)] * 6
        planner = self._planner(answers)
        dirty = DRCReport(violations=({"type": "shorting_items"},))

        with self.assertRaisesRegex(RuntimeError, "did not converge"):
            design_with_repair(
                INTENT,
                FakeProject(),
                planner,
                drc=lambda project: dirty,
                max_rounds=3,
            )

    def test_apply_failure_is_fed_back_as_a_finding(self) -> None:
        """An invalid plan (e.g. a footprint library that is not installed)
        validates atomically, so the loop must feed the error back to the
        planner instead of crashing - that is the repair round an LLM needs
        after naming a library KiCad does not ship."""

        class RejectingFirst:
            """Crashes apply_ops once, then accepts (simulating a plan
            naming a missing library followed by a corrected one)."""

            def __init__(self) -> None:
                self.seen = 0

            def footprint_library_dir(self) -> None:  # precheck sees this
                return None

            def set_board_outline(self, **kwargs) -> None:
                self.seen += 1

            def add_net(self, **kwargs) -> None:
                self.seen += 1

            def place_component(self, **kwargs) -> None:
                self.seen += 1

            def add_track(self, **kwargs) -> None:
                self.seen += 1

            def add_via(self, **kwargs) -> None:
                self.seen += 1

        # apply_ops raises on the undeclared-net plan; the planner's repair
        # answer fixes it, and the loop converges against clean DRC.
        driver = RecordingComplete(
            [json.dumps(INVALID_PLAN), json.dumps(CLEAN_PLAN)]
        )
        planner = LLMPlanner(driver)
        project = RejectingFirst()
        result = design_with_repair(
            INTENT,
            project,
            planner,
            drc=lambda p: DRCReport(),
            max_rounds=3,
        )
        # The corrected plan is the one that converged.
        self.assertEqual(len(result.ops), 7)
        self.assertGreater(project.seen, 0)
        # The atomic-validation error was fed back, not raised.
        feedback = driver.calls[-1][-1]["content"]
        self.assertIn("undeclared net '/LATE'", feedback)
        self.assertIn("invalid_plan", feedback)


class ParseAliasTests(unittest.TestCase):
    """Models speak dialects; the parser must not spend a repair round on
    vocabulary alone (measured on this endpoint: nemotron-ultra emits
    action/add_component/ref, which are one alias map away from canonical).
    """

    def test_action_and_component_aliases_are_normalized(self) -> None:
        ops = parse_ops(json.dumps({
            "ops": [
                {"action": "create_board", "origin": [0, 0], "width": 10,
                 "height": 10},
                {"action": "add_component", "ref": "U1", "fp": "Timer:NE555P",
                 "value": "NE555", "at": [5, 5], "pad_nets": {"8": "/VBUS"}},
                {"action": "add_trace", "net": "/VBUS", "from": [1, 1],
                 "to": [2, 2], "layer": "F.Cu"},
            ]
        }))
        kinds = [type(op).__name__ for op in ops]
        self.assertEqual(kinds, ["SetBoardOutline", "PlaceComponent", "AddTrack"])
        self.assertEqual(ops[1].reference, "U1")
        self.assertEqual(ops[1].position, (5, 5))
        self.assertEqual(ops[1].footprint, "Timer:NE555P")
        self.assertEqual(ops[2].start, (1, 1))

    def test_non_object_op_entries_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "not an object"):
            parse_ops(json.dumps({"ops": ["design the board"]}))


class SseContentTests(unittest.TestCase):
    """The NVIDIA endpoint answers reasoning models with SSE; a silent
    non-streaming read was the 'hang' the chain was rebuilt to avoid."""

    @staticmethod
    def _sse(chunks: list[str]) -> bytes:
        return ("".join(
            f"data: {c}\n\n" for c in chunks
        )).encode("utf-8")

    def test_sse_concatenates_content_and_drops_reasoning(self) -> None:
        raw = self._sse([
            json.dumps({"choices": [{"delta": {"reasoning_content": "plan"}}]}),
            json.dumps({"choices": [{"delta": {"content": '{"ops":'}}]}),
            json.dumps({"choices": [{"delta": {"content": " []}"}}]}),
            "[DONE]",
        ])
        self.assertEqual(_sse_content(raw), '{"ops": []}')

    def test_non_stream_json_body_is_accepted(self) -> None:
        body = json.dumps({"choices": [{"message": {"content": "answer"}}]})
        self.assertEqual(_sse_content(body.encode()), "answer")

    def test_ignores_keepalives_and_malformed_events(self) -> None:
        raw = (
            ": keepalive\n\n"
            + f"data: {json.dumps({'choices': [{'delta': {'content': 'ok'}}]})}\n\n"
            + "data: {not json}\n\n"
        ).encode()
        self.assertEqual(_sse_content(raw), "ok")


class FallbackChainTests(unittest.TestCase):
    """The chain must fall through on PARSE failures too - a fast model
    answering in prose (measured: nemotron-nano, 11s) must not be the end
    of the round."""

    def _planner_with(self, behaviours):
        import ai_kicad.agent.llm as llm

        calls = []

        def fake_driver(**kwargs):
            calls.append(kwargs)
            return behaviours[len(calls) - 1]

        original = llm.nvidia_driver
        llm.nvidia_driver = fake_driver
        self.addCleanup(setattr, llm, "nvidia_driver", original)
        return llm.nvidia_planner(api_key="test-key"), calls

    def test_falls_through_to_the_model_that_speaks_schema(self) -> None:
        good = json.dumps({"ops": [{"op": "add_net", "name": "/VBUS"}]})
        behaviours = [
            lambda messages: "sure, here is a plan in prose",
            lambda messages: json.dumps({"ops": [{"op": "teleport"}]}),
            lambda messages: good,
        ]
        planner, calls = self._planner_with(behaviours)
        ops = planner.plan(INTENT)
        self.assertEqual([type(o).__name__ for o in ops], ["AddNet"])
        self.assertEqual(len(calls), 3)

    def test_raises_when_every_model_fails(self) -> None:
        behaviours = [lambda messages: (_ for _ in ()).throw(
            TimeoutError("read timed out"))] * 4
        planner, _ = self._planner_with(behaviours)
        with self.assertRaisesRegex(RuntimeError, "every planner model failed"):
            planner.plan(INTENT)


if __name__ == "__main__":
    unittest.main()
