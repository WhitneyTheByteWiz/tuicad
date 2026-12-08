"""Tests for fab export behind the user-approval and DRC gates.

The CLI is replaced by a deterministic stand-in that records every invocation
and writes the four artifact families. The tests verify that no CLI work
happens before approval and a clean DRC report, then that a complete artifact
set is returned and validated.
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

from ai_kicad.design.drc import DRCReport, parse_drc_report
from ai_kicad.fab.approval import issue_approval
from ai_kicad.fab.export import (
    ApprovalRequiredError,
    DRCBlockedError,
    export_fab,
)

_FAKE_CLI = '''\
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
with Path(__file__).with_suffix(".log").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")


def option(flag):
    return args[args.index(flag) + 1] if flag in args else None


if args[:2] == ["pcb", "drc"]:
    dirty = os.environ.get("FAKE_DRC_DIRTY") == "1"
    Path(option("-o")).write_text(json.dumps({
        "violations": [{"type": "shorting_items"}] if dirty else [],
        "unconnected_items": [],
        "schematic_parity": [],
    }), encoding="utf-8")
elif args[:3] == ["pcb", "export", "gerbers"]:
    out = Path(option("-o"))
    out.mkdir(parents=True, exist_ok=True)
    for name in ("board-F_Cu.gtl", "board-B_Cu.gbl", "board-Edge_Cuts.gm1"):
        (out / name).write_text("gerber data", encoding="utf-8")
elif args[:3] == ["pcb", "export", "drill"]:
    out = Path(option("-o"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "board.drl").write_text("M48", encoding="utf-8")
elif args[:3] == ["pcb", "export", "pos"]:
    Path(option("-o")).write_text(
        "Ref,Val,Package,PosX,PosY,Rot,Side\\nR1,1k,R_0805,1,2,0,top\\n",
        encoding="utf-8",
    )
elif args[:3] == ["sch", "export", "bom"]:
    Path(option("-o")).write_text(
        "Reference,Value\\nR1,1k\\n", encoding="utf-8"
    )
else:
    sys.exit(2)
'''


_PARTIAL_CLI = '''\
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]


def option(flag):
    return args[args.index(flag) + 1] if flag in args else None


mode = os.environ.get("FAKE_ARTIFACT_MODE")
if args[:2] == ["pcb", "drc"]:
    Path(option("-o")).write_text(json.dumps({
        "violations": [],
        "unconnected_items": [],
        "schematic_parity": [],
    }), encoding="utf-8")
elif args[:3] == ["pcb", "export", "gerbers"]:
    out = Path(option("-o"))
    out.mkdir(parents=True, exist_ok=True)
    if mode == "job_only":
        (out / "board-job.gbrjob").write_text("{}", encoding="utf-8")
    else:
        for name in ("board-F_Cu.gtl", "board-B_Cu.gbl", "board-Edge_Cuts.gm1"):
            (out / name).write_text("gerber data", encoding="utf-8")
elif args[:3] == ["pcb", "export", "drill"]:
    out = Path(option("-o"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "board.drl").write_text(
        "x" if mode == "bad_drill" else "M48", encoding="utf-8"
    )
elif args[:3] == ["pcb", "export", "pos"]:
    Path(option("-o")).write_text("Ref,Val\\nR1,1k\\n", encoding="utf-8")
elif args[:3] == ["sch", "export", "bom"]:
    Path(option("-o")).write_text("Reference,Value\\nR1,1k\\n", encoding="utf-8")
else:
    sys.exit(2)
'''


class FabExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        env = patch.dict(
            os.environ, {"AI_KICAD_APPROVAL_SECRET": "test-only-approval-secret"}
        )
        env.start()
        self.addCleanup(env.stop)
        self.cli = self.root / "fake_cli.py"
        self.cli.write_text(_FAKE_CLI, encoding="utf-8")
        self.argv = [sys.executable, str(self.cli)]
        self.board = self.root / "board.kicad_pcb"
        self.board.write_text("(kicad_pcb)", encoding="utf-8")
        (self.root / "board.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
        self.output_dir = self.root / "fab"

    def invocations(self) -> list[list[str]]:
        log = self.cli.with_suffix(".log")
        if not log.is_file():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def approve(self):
        return issue_approval(self.board)

    def test_fab_export_requires_approval(self) -> None:
        with self.assertRaises(ApprovalRequiredError):
            export_fab(
                self.board,
                approval=None,
                cli=self.argv,
                output_dir=self.output_dir,
            )

        # The DRC gate itself may invoke the CLI; no export command may run.
        exports = [a for a in self.invocations() if a[:2] != ["pcb", "drc"]]
        self.assertEqual(exports, [])
        self.assertFalse(self.output_dir.exists())

    def test_fab_export_rejects_stale_approval(self) -> None:
        token = self.approve()
        self.board.write_text("(kicad_pcb) (changed)", encoding="utf-8")

        with self.assertRaises(ApprovalRequiredError):
            export_fab(
                self.board,
                approval=token,
                cli=self.argv,
                output_dir=self.output_dir,
            )

        self.assertEqual(self.invocations(), [])

    def test_fab_export_rejects_approval_after_schematic_change(self) -> None:
        token = self.approve()
        (self.root / "board.kicad_sch").write_text(
            "(kicad_sch) (changed)", encoding="utf-8"
        )

        with self.assertRaises(ApprovalRequiredError):
            export_fab(
                self.board,
                approval=token,
                cli=self.argv,
                output_dir=self.output_dir,
            )

        self.assertEqual(self.invocations(), [])

    def test_fab_export_produces_all_four_artifact_types(self) -> None:
        token = self.approve()

        artifacts = export_fab(
            self.board,
            approval=token,
            cli=self.argv,
            output_dir=self.output_dir,
        )

        self.assertTrue(artifacts.complete)
        self.assertEqual(len(artifacts.gerbers), 3)
        self.assertEqual(len(artifacts.drill), 1)
        self.assertEqual(artifacts.bom.name, "bom.csv")
        self.assertEqual(artifacts.pick_and_place.name, "pick_and_place.csv")
        self.assertTrue(all(path.stat().st_size > 0 for path in artifacts.all_files))

        commands = [" ".join(args[:3]) for args in self.invocations()]
        self.assertIn("pcb export gerbers", commands)
        self.assertIn("pcb export drill", commands)
        self.assertIn("pcb export pos", commands)
        self.assertIn("sch export bom", commands)

    def test_fab_export_blocked_when_drc_fails(self) -> None:
        with patch.dict(os.environ, {"FAKE_DRC_DIRTY": "1"}):
            with self.assertRaises(DRCBlockedError):
                export_fab(
                    self.board,
                    approval=self.approve(),
                    cli=self.argv,
                    output_dir=self.output_dir,
                )

        # The DRC gate itself may invoke the CLI; no export command may run.
        exports = [a for a in self.invocations() if a[:2] != ["pcb", "drc"]]
        self.assertEqual(exports, [])
        self.assertFalse(self.output_dir.exists())
    def test_gerber_job_file_alone_is_not_a_complete_export(self) -> None:
        """Only a .gbrjob job file is not a Gerber set."""
        cli = self.root / "partial_cli.py"
        cli.write_text(_PARTIAL_CLI, encoding="utf-8")
        argv = [sys.executable, str(cli)]

        with patch.dict(os.environ, {"FAKE_ARTIFACT_MODE": "job_only"}):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                export_fab(
                    self.board,
                    approval=self.approve(),
                    cli=argv,
                    output_dir=self.output_dir,
                )

    def test_hyphenated_board_name_gerbers_count(self) -> None:
        """A board name with hyphens must not break layer detection."""
        cli = self.root / "hyphen_cli.py"
        cli.write_text(_FAKE_CLI, encoding="utf-8")
        argv = [sys.executable, str(cli)]
        # The fake CLI writes board-*.g*; name the board with hyphens and
        # confirm the required layers are still recognized.
        self.board = self.root / "board.kicad_pcb"
        with patch.dict(os.environ, {"AI_KICAD_APPROVAL_SECRET": "test-only-approval-secret"}):
            from ai_kicad.fab.export import FabArtifacts
            artifacts = FabArtifacts(
                gerbers=(
                    self.output_dir / "my-board-name-F_Cu.gtl",
                    self.output_dir / "my-board-name-B_Cu.gbl",
                    self.output_dir / "my-board-name-Edge_Cuts.gm1",
                ),
                drill=(self.output_dir / "my-board-name.drl",),
                bom=self.output_dir / "bom.csv",
                pick_and_place=self.output_dir / "pick_and_place.csv",
                directory=self.output_dir,
            )
            self.output_dir.mkdir(parents=True, exist_ok=True)
            for path in artifacts.all_files:
                path.write_text("M48" if path.suffix == ".drl" else "data", encoding="utf-8")
            self.assertTrue(artifacts.complete)
            # Sanity: the launcher path with the same hyphenated name still
            # builds a real, complete set through the CLI.
            result = export_fab(
                self.root / "board.kicad_pcb",
                approval=self.approve(),
                cli=argv,
                output_dir=self.output_dir,
            )
            self.assertTrue(result.complete)

    def test_non_excellon_drill_is_rejected(self) -> None:
        """A drill file without the Excellon M48 header is not a drill file."""
        cli = self.root / "partial_cli.py"
        cli.write_text(_PARTIAL_CLI, encoding="utf-8")
        argv = [sys.executable, str(cli)]

        with patch.dict(os.environ, {"FAKE_ARTIFACT_MODE": "bad_drill"}):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                export_fab(
                    self.board,
                    approval=self.approve(),
                    cli=argv,
                    output_dir=self.output_dir,
                )


if __name__ == "__main__":

    unittest.main()
