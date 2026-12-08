"""Integration test for the real pcbnew-backed project handle.

Runs only under KiCad's bundled Python (the interpreter that can import
``pcbnew``); skipped elsewhere so the unit suite stays interpreter-agnostic.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    import pcbnew
except ImportError:  # pragma: no cover - environment guard
    pcbnew = None  # type: ignore[assignment]

from ai_kicad.design.apply import KicadProject, apply_ops
from ai_kicad.design.ops import (
    AddNet,
    AddTrack,
    AddVia,
    PlaceComponent,
    SetBoardOutline,
)


@unittest.skipUnless(pcbnew is not None, "pcbnew requires KiCad's bundled Python")
class KicadProjectTests(unittest.TestCase):
    def test_apply_ops_creates_reloadable_kicad_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "design.kicad_pcb"
            project = KicadProject(path)

            applied = apply_ops(
                project,
                [
                    SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
                    AddNet("/VCC"),
                    AddNet("/GND"),
                    AddNet("/LED_A"),
                    PlaceComponent(
                        reference="R1",
                        value="1k",
                        footprint="Resistor_SMD:R_0805_2012Metric",
                        position=(60.0, 60.0),
                        pad_nets={"1": "/VCC", "2": "/LED_A"},
                    ),
                    PlaceComponent(
                        reference="D1",
                        value="LED",
                        footprint="LED_SMD:LED_0805_2012Metric",
                        position=(80.0, 60.0),
                        pad_nets={"1": "/LED_A", "2": "/GND"},
                    ),
                    AddTrack(net="/LED_A", start=(61.0, 60.0), end=(79.0, 60.0)),
                    AddVia(net="/VCC", position=(58.0, 60.0)),
                ],
            )
            project.save()

            self.assertTrue(path.is_file())
            self.assertTrue(path.with_suffix(".kicad_pro").is_file())

            board = pcbnew.LoadBoard(str(path))
            footprints = {fp.GetReference(): fp for fp in board.GetFootprints()}
            self.assertEqual(sorted(footprints), ["D1", "R1"])
            self.assertEqual(
                {
                    f"{ref}.{pad.GetNumber()}": pad.GetNetname()
                    for ref, fp in footprints.items()
                    for pad in fp.Pads()
                    if pad.GetNetname()
                },
                {
                    "R1.1": "/VCC",
                    "R1.2": "/LED_A",
                    "D1.1": "/LED_A",
                    "D1.2": "/GND",
                },
            )
            self.assertEqual(len(board.GetTracks()), 2)
            self.assertEqual(
                sum(1 for item in board.GetTracks() if item.Type() == pcbnew.PCB_VIA_T),
                1,
            )
            self.assertEqual(applied.operations, 8)
            self.assertEqual(applied.components, ("R1", "D1"))

    def test_handle_rejects_net_before_declaration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = KicadProject(Path(tmp) / "design.kicad_pcb")

            with self.assertRaisesRegex(ValueError, "net 'LATE' has not been added"):
                project.add_track(
                    net="LATE",
                    start=(0.0, 0.0),
                    end=(1.0, 1.0),
                    layer="F.Cu",
                    width=0.25,
                )

    def test_handle_rejects_unknown_layer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = KicadProject(Path(tmp) / "design.kicad_pcb")

            with self.assertRaisesRegex(ValueError, "unknown board layer"):
                project.add_track(
                    net="VCC",
                    start=(0.0, 0.0),
                    end=(1.0, 1.0),
                    layer="NoSuchLayer",
                    width=0.25,
                )
            with self.assertRaisesRegex(ValueError, "unknown board layer"):
                project.add_via(
                    net="VCC",
                    position=(1.0, 1.0),
                    diameter=0.8,
                    drill=0.4,
                    layers=("F.Cu", "NoSuchLayer"),
                )

    def test_handle_rejects_unknown_footprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = KicadProject(Path(tmp) / "design.kicad_pcb")

            with self.assertRaisesRegex(ValueError, "footprint.*not found"):
                project.place_component(
                    reference="R1",
                    value="1k",
                    footprint="Resistor_SMD:NoSuchFootprint",
                    position=(60.0, 60.0),
                    rotation=0.0,
                    layer="F.Cu",
                    pad_nets={},
                )


    def test_reopening_existing_board_preserves_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "design.kicad_pcb"
            first = KicadProject(path)
            apply_ops(
                first,
                [
                    SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
                    AddNet("/VCC"),
                    PlaceComponent(
                        reference="R1",
                        value="1k",
                        footprint="Resistor_SMD:R_0805_2012Metric",
                        position=(60.0, 60.0),
                        pad_nets={"1": "/VCC"},
                    ),
                ],
            )
            first.save()

            reopened = KicadProject(path)
            reopened.save()

            board = pcbnew.LoadBoard(str(path))
            self.assertEqual(
                sorted(fp.GetReference() for fp in board.GetFootprints()), ["R1"]
            )


if __name__ == "__main__":
    unittest.main()
