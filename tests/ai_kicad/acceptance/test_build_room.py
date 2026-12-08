"""End-to-end build test: the PCB STORAGE ROOM layout.

Runs the real pipeline (pcbnew project, kicad-cli DRC, approval-gated fab
export, kicad-cli 3D export) under KiCad's bundled Python and asserts the
organized build directory a fresh session would find.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
TESTS = Path(__file__).resolve().parents[1]
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

try:
    import pcbnew
except ImportError:  # pragma: no cover - environment guard
    pcbnew = None  # type: ignore[assignment]

from ai_kicad.build import build_board

_SPEC = importlib.util.spec_from_file_location(
    "acceptance_harness",
    Path(__file__).resolve().parent / "test_end_to_end.py",
)
_HARNESS = importlib.util.module_from_spec(_SPEC)
sys.modules["acceptance_harness"] = _HARNESS
_SPEC.loader.exec_module(_HARNESS)


@unittest.skipUnless(pcbnew is not None, "pcbnew requires KiCad's bundled Python")
class BuildRoomTests(unittest.TestCase):
    def test_build_files_the_storage_room(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Path(tmp) / "PCB STORAGE ROOM"
            env = {
                "AI_KICAD_APPROVAL_SECRET": "build-room-test-secret",
                "PYTHONPATH": "src",
            }
            import unittest.mock as mock

            with mock.patch.dict(os.environ, env):
                record = build_board(
                    _HARNESS.INTENT_TEXT,
                    _HARNESS.Stub555Planner(),
                    _HARNESS.write_schematic,
                    name="flasher",
                    storage_root=storage,
                    stamp="20261207-120000",
                    auto_approve=True,
                )

            build_dir = storage / "flasher-20261207-120000"
            self.assertEqual(record.directory, build_dir)

            self.assertTrue(record.spec.is_file())
            self.assertTrue(record.report.is_file())
            board = build_dir / "design" / "flasher.kicad_pcb"
            schematic = build_dir / "design" / "flasher.kicad_sch"
            self.assertTrue(board.is_file())
            self.assertTrue(schematic.is_file())
            self.assertTrue(board.with_suffix(".kicad_pro").is_file())

            self.assertTrue(record.fab.complete)
            self.assertTrue(record.glb.is_file())
            self.assertTrue(record.step.is_file())
            self.assertGreater(record.glb.stat().st_size, 1000)
            self.assertGreater(record.step.stat().st_size, 1000)

            report = record.report.read_text(encoding="utf-8")
            self.assertIn("0 violations, 0 unconnected, 0 parity", report)
            self.assertIn("Export gate: clean", report)

            reloaded = pcbnew.LoadBoard(str(board))
            self.assertTrue(reloaded.GetFootprints())


if __name__ == "__main__":
    unittest.main()
