"""Tests for the DRC gate that blocks fab export on violations.

The unit tests exercise report parsing and the export veto with CLI-shaped
JSON; the integration tests run the real ``kicad-cli pcb drc`` when KiCad is
available, so the gate is pinned against the actual machine-readable report.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ai_kicad.design.apply import KicadProject, apply_ops
from ai_kicad.design.drc import DRCReport, canExport, find_kicad_cli, parse_drc_report, run_drc
from ai_kicad.design.ops import AddNet, AddTrack, PlaceComponent, SetBoardOutline
from ai_kicad.fab.approval import issue_approval
from ai_kicad.fab.export import DRCBlockedError, export_fab

try:
    import pcbnew
except ImportError:  # pragma: no cover - environment guard
    pcbnew = None  # type: ignore[assignment]


def _payload(
    violations: list[dict] | None = None,
    unconnected: list[dict] | None = None,
    parity: list[dict] | None = None,
) -> dict:
    """Build a minimal kicad-cli DRC JSON payload."""
    return {
        "violations": violations or [],
        "unconnected_items": unconnected or [],
        "schematic_parity": parity or [],
    }


def _violation(kind: str) -> dict:
    return {"type": kind, "severity": "error", "description": f"{kind} found", "items": []}


# A stand-in kicad-cli: writes a violation report to the -o argument and
# records its argv so the test can verify how run_drc invokes the CLI.
_FAKE_CLI = '''\
import json
import sys
from pathlib import Path

args = sys.argv[1:]
out = Path(args[args.index("-o") + 1])
out.write_text(json.dumps({
    "violations": [
        {"type": "shorting_items", "severity": "error", "description": "short", "items": []}
    ],
    "unconnected_items": [],
    "schematic_parity": [],
    "source": "board.kicad_pcb",
}), encoding="utf-8")
Path(__file__).with_suffix(".argv.json").write_text(json.dumps(args), encoding="utf-8")
'''

_FAILING_CLI = '''\
import sys
sys.exit(2)
'''


class DrcGateTests(unittest.TestCase):
    def test_export_blocked_when_drc_violations(self) -> None:
        report = parse_drc_report(
            json.dumps(_payload(violations=[_violation("shorting_items")]))
        )

        self.assertEqual(len(report.violations), 1)
        self.assertEqual(report.violations[0]["type"], "shorting_items")
        self.assertFalse(canExport(report))

    def test_export_allowed_when_drc_clean(self) -> None:
        report = parse_drc_report(json.dumps(_payload()))

        self.assertTrue(report.clean)
        self.assertTrue(canExport(report))

    def test_unconnected_items_block_export(self) -> None:
        report = parse_drc_report(
            json.dumps(_payload(unconnected=[_violation("unconnected_items")]))
        )

        self.assertEqual(len(report.unconnected_items), 1)
        self.assertFalse(canExport(report))

    def test_schematic_parity_issues_block_export(self) -> None:
        report = parse_drc_report(
            json.dumps(_payload(parity=[_violation("lib_symbol_issues")]))
        )

        self.assertEqual(len(report.schematic_parity), 1)
        self.assertFalse(canExport(report))

    def test_empty_report_is_clean(self) -> None:
        self.assertTrue(canExport(DRCReport()))

    def test_parse_drc_report_rejects_non_object(self) -> None:
        with self.assertRaisesRegex(ValueError, "JSON object"):
            parse_drc_report("[]")

    def test_parse_drc_report_rejects_invalid_json(self) -> None:
        with self.assertRaises(ValueError):
            parse_drc_report("not json")

    def test_parse_drc_report_rejects_non_list_section(self) -> None:
        with self.assertRaisesRegex(ValueError, "violations"):
            parse_drc_report(json.dumps({"violations": {}}))

    def test_parse_drc_report_requires_violations_section(self) -> None:
        with self.assertRaisesRegex(ValueError, "violations"):
            parse_drc_report(json.dumps({"unconnected_items": []}))

    def test_parse_drc_report_accepts_optional_sections_missing(self) -> None:
        report = parse_drc_report(json.dumps({"violations": []}))

        self.assertTrue(canExport(report))


class RunDrcTests(unittest.TestCase):
    def test_run_drc_reads_cli_json_and_blocks_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli = root / "fake_cli.py"
            cli.write_text(_FAKE_CLI, encoding="utf-8")
            board = root / "board.kicad_pcb"
            board.write_text("(kicad_pcb)", encoding="utf-8")

            report = run_drc(board, cli=[sys.executable, str(cli)])

            self.assertEqual(report.source, "board.kicad_pcb")
            self.assertFalse(canExport(report))
            args = json.loads(cli.with_suffix(".argv.json").read_text(encoding="utf-8"))
            self.assertEqual(args[:4], ["pcb", "drc", "--format", "json"])
            self.assertIn("--schematic-parity", args)
            self.assertIn(str(board), args)
            self.assertEqual(args.count("-o"), 1)

    def test_run_drc_requires_saved_board(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp) / "missing.kicad_pcb"
            with self.assertRaisesRegex(FileNotFoundError, "save"):
                run_drc(board, cli=[sys.executable, "-c", "pass"])

    def test_run_drc_rejects_cli_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli = root / "failing_cli.py"
            cli.write_text(_FAILING_CLI, encoding="utf-8")
            board = root / "board.kicad_pcb"
            board.write_text("(kicad_pcb)", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "exited 2"):
                run_drc(board, cli=[sys.executable, str(cli)])


@unittest.skipUnless(pcbnew is not None, "pcbnew requires KiCad's bundled Python")
class DrcCliIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.cli = find_kicad_cli()
        except FileNotFoundError as exc:  # pragma: no cover - environment guard
            self.skipTest(str(exc))

    def test_run_drc_blocks_export_on_real_violations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = KicadProject(Path(tmp) / "dirty.kicad_pcb")
            apply_ops(
                project,
                [
                    SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
                    AddNet("/VCC"),
                    AddNet("/GND"),
                    AddTrack(net="/VCC", start=(55.0, 55.0), end=(85.0, 55.0)),
                    AddTrack(net="/GND", start=(70.0, 50.0), end=(70.0, 60.0)),
                ],
            )

            # No explicit save: run_drc must check the current in-memory design.
            report = run_drc(project, cli=self.cli)

            self.assertTrue(report.violations)
            self.assertFalse(canExport(report))

    def test_run_drc_allows_export_on_clean_board(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = KicadProject(Path(tmp) / "clean.kicad_pcb")
            apply_ops(
                project,
                [
                    SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
                    AddNet("/VCC"),
                    AddNet("/GND"),
                    PlaceComponent(
                        reference="R1",
                        value="1k",
                        footprint="Resistor_SMD:R_0805_2012Metric",
                        position=(60.0, 60.0),
                        pad_nets={"1": "/VCC", "2": "/GND"},
                    ),
                ],
            )

            report = run_drc(project, cli=self.cli)

            self.assertTrue(report.clean)
            self.assertTrue(canExport(report))


    def test_dirty_board_never_exports_even_when_approved(self) -> None:
        """A valid approval must not unlock export of a DRC-dirty board.

        Pins the seam closed: export_fab runs its own DRC through the real
        CLI, so no report supplied by (or fabricated for) the caller can
        wave a dirty board through G3.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = KicadProject(root / "dirty.kicad_pcb")
            apply_ops(
                project,
                [
                    SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
                    AddNet("/VCC"),
                    AddNet("/GND"),
                    AddTrack(net="/VCC", start=(55.0, 55.0), end=(85.0, 55.0)),
                    AddTrack(net="/GND", start=(70.0, 50.0), end=(70.0, 60.0)),
                ],
            )
            schematic = root / "dirty.kicad_sch"
            schematic.write_text("(kicad_sch (version 20260101) (generator test))", encoding="utf-8")

            with patch.dict(os.environ, {"AI_KICAD_APPROVAL_SECRET": "test-secret"}):
                approval = issue_approval(project, schematic=schematic)
                with self.assertRaises(DRCBlockedError):
                    export_fab(
                        project,
                        approval,
                        cli=self.cli,
                        output_dir=root / "fab",
                    )


if __name__ == "__main__":
    unittest.main()
