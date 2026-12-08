"""Regression tests for the fab-export approval/artifact review findings.

Finding 1: the BOM schematic must be part of the approved design identity.
Finding 2: an approval token must be signed by the user-facing issuer, not
           self-minted by in-process agent code.
Finding 3: stale files in the output directory must not satisfy completeness.

The CLI is a deterministic stand-in that records argv and (in the working
fixture) writes all four artifact families; the no-op variant exits 0 without
writing anything.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ai_kicad.design.drc import DRCReport
from ai_kicad.fab.approval import issue_approval
from ai_kicad.fab.export import (
    ApprovalRequiredError,
    ApprovalToken,
    export_fab,
)
from ai_kicad.fab.token import ApprovalSecretError, ApprovalToken

_SECRET = "test-only-approval-secret"

_FAKE_CLI = '''\
import json
import sys
from pathlib import Path

args = sys.argv[1:]
with Path(__file__).with_suffix(".log").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")


def option(flag):
    return args[args.index(flag) + 1] if flag in args else None


if args[:2] == ["pcb", "drc"]:
    Path(option("-o")).write_text(json.dumps({
        "violations": [],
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
        "Ref,Val\\nR1,1k\\n", encoding="utf-8"
    )
elif args[:3] == ["sch", "export", "bom"]:
    Path(option("-o")).write_text(
        "Reference,Value\\nR1,1k\\n", encoding="utf-8"
    )
else:
    sys.exit(2)
'''

_NOOP_CLI = '''\
import json
import sys
from pathlib import Path

args = sys.argv[1:]
with Path(__file__).with_suffix(".log").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["pcb", "drc"]:
    # DRC is clean; the point of this stand-in is that it exports nothing.
    out = args[args.index("-o") + 1]
    Path(out).write_text(json.dumps({
        "violations": [],
        "unconnected_items": [],
        "schematic_parity": [],
    }), encoding="utf-8")
# Intentionally succeed without writing any artifact.
'''


class FabExportSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

        env = patch.dict(os.environ, {"AI_KICAD_APPROVAL_SECRET": _SECRET})
        env.start()
        self.addCleanup(env.stop)

        self.board = self.root / "board.kicad_pcb"
        self.board.write_text("(kicad_pcb)", encoding="utf-8")
        self.schematic = self.root / "approved.kicad_sch"
        self.schematic.write_text("(kicad_sch approved)", encoding="utf-8")
        self.alternate_schematic = self.root / "alternate.kicad_sch"
        self.alternate_schematic.write_text(
            "(kicad_sch alternate)", encoding="utf-8"
        )

        self.cli = self.root / "fake_cli.py"
        self.cli.write_text(_FAKE_CLI, encoding="utf-8")
        self.argv = [sys.executable, str(self.cli)]
        self.noop_cli = self.root / "noop_cli.py"
        self.noop_cli.write_text(_NOOP_CLI, encoding="utf-8")
        self.noop_argv = [sys.executable, str(self.noop_cli)]
        self.output_dir = self.root / "fab"

    def invocations(self, cli: Path | None = None) -> list[list[str]]:
        log = (cli or self.cli).with_suffix(".log")
        if not log.is_file():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def approve(self, *, schematic: Path | None = None, ttl: int = 900) -> ApprovalToken:
        return issue_approval(
            self.board,
            schematic=self.schematic if schematic is None else schematic,
            ttl_seconds=ttl,
            now=time.time(),
        )

    def test_approval_token_json_round_trip(self) -> None:
        """The user's handoff format (issuer JSON) is accepted by the gate."""
        token = ApprovalToken.from_json(self.approve().to_json())

        artifacts = export_fab(
            self.board,
            approval=token,
            cli=self.argv,
            schematic=self.schematic,
            output_dir=self.output_dir,
        )

        self.assertTrue(artifacts.complete)

    def test_fab_export_rejects_unapproved_schematic_override(self) -> None:
        """Finding 1: an unapproved schematic cannot feed the BOM export."""
        token = self.approve()

        with self.assertRaises(ApprovalRequiredError):
            export_fab(
                self.board,
                approval=token,
                cli=self.argv,
                schematic=self.alternate_schematic,
                output_dir=self.output_dir,
            )

        self.assertEqual(self.invocations(), [])
        self.assertFalse(self.output_dir.exists())

    def test_fab_export_uses_approved_schematic_override_when_approved(self) -> None:
        """The override is legal only when the user approved that exact file."""
        token = self.approve(schematic=self.alternate_schematic)

        artifacts = export_fab(
            self.board,
            approval=token,
            cli=self.argv,
            schematic=self.alternate_schematic,
            output_dir=self.output_dir,
        )

        self.assertTrue(artifacts.complete)
        bom_commands = [args for args in self.invocations() if args[:3] == ["sch", "export", "bom"]]
        self.assertEqual(len(bom_commands), 1)
        self.assertEqual(bom_commands[0][-1], str(self.alternate_schematic))

    def test_fab_export_rejects_self_minted_approval(self) -> None:
        """Finding 2: a token fabricated in-process is refused by the gate."""
        token = self.approve()
        forged = replace(token, signature="agent-forged")

        with self.assertRaises(ApprovalRequiredError):
            export_fab(
                self.board,
                approval=forged,
                cli=self.argv,
                schematic=self.schematic,
                output_dir=self.output_dir,
            )

        self.assertEqual(self.invocations(), [])
        self.assertFalse(self.output_dir.exists())

    def test_export_module_cannot_issue_approvals(self) -> None:
        """Finding 2: issuance lives only in the user-facing layer."""
        from ai_kicad.fab import export as export_module

        self.assertFalse(hasattr(ApprovalToken, "for_project"))
        self.assertFalse(hasattr(export_module, "issue_approval"))

    def test_fab_export_rejects_expired_approval(self) -> None:
        # Mint a token that is genuinely expired at issue time, so verification
        # reaches the expiry branch rather than failing earlier on signature.
        stale = issue_approval(
            self.board,
            schematic=self.schematic,
            ttl_seconds=1,
            now=time.time() - 60,
        )

        with self.assertRaisesRegex(ApprovalRequiredError, "expired"):
            export_fab(
                self.board,
                approval=stale,
                cli=self.argv,
                schematic=self.schematic,
                output_dir=self.output_dir,
            )

        self.assertEqual(self.invocations(), [])

    def test_fab_export_fails_closed_without_secret(self) -> None:
        token = self.approve()  # issued while the secret is configured
        with patch.dict(os.environ, {"AI_KICAD_APPROVAL_SECRET": "", "AI_KICAD_APPROVAL_SECRET_FILE": ""}):
            with self.assertRaises(ApprovalSecretError):
                export_fab(
                    self.board,
                    approval=token,
                        cli=self.argv,
                    output_dir=self.output_dir,
                )

        self.assertEqual(self.invocations(), [])

    def test_fab_export_rejects_stale_artifacts(self) -> None:
        """Finding 3: no-op CLI + stale files must not look like a complete export."""
        self.output_dir.mkdir()
        stale = (
            self.output_dir / "old-F_Cu.gtl",
            self.output_dir / "old.drl",
            self.output_dir / "bom.csv",
            self.output_dir / "pick_and_place.csv",
        )
        for path in stale:
            path.write_text("stale", encoding="utf-8")

        with self.assertRaises(RuntimeError):
            export_fab(
                self.board,
                approval=self.approve(),
                cli=self.noop_argv,
                schematic=self.schematic,
                output_dir=self.output_dir,
            )

        # A fresh export must not inherit artifacts from an earlier run.
        for path in stale:
            self.assertFalse(path.exists(), f"stale artifact survived: {path}")
        commands = [" ".join(a[:3]) for a in self.invocations(self.noop_cli)]
        self.assertIn("pcb export gerbers", commands)


if __name__ == "__main__":
    unittest.main()
