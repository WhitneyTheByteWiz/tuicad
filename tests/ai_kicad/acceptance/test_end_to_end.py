"""v1 acceptance: 555 LED flasher, intent -> design -> DRC -> approval -> fab.

This exercises the real pipeline against the installed KiCad: a deterministic
planner stands in for the LLM design step, but every downstream gate is the
production implementation (design ops -> pcbnew project -> kicad-cli DRC ->
user approval token -> kicad-cli fab export).

Run under KiCad's bundled Python::

    & "C:\\Program Files\\KiCad\\10.0\\bin\\python.exe" -m unittest \
        tests.ai_kicad.acceptance.test_end_to_end -v
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    import pcbnew  # noqa: F401 - environment guard and pad-coordinate helper
except ImportError:  # pragma: no cover - environment guard
    pcbnew = None  # type: ignore[assignment]

from ai_kicad.agent.loop import run_design_loop
from ai_kicad.design.apply import KicadProject
from ai_kicad.design.drc import DRCReport, canExport, run_drc
from ai_kicad.design.ops import (
    AddNet,
    AddTrack,
    AddVia,
    DesignOp,
    PlaceComponent,
    Point,
    SetBoardOutline,
    UserIntent,
)
from ai_kicad.fab.approval import issue_approval
from ai_kicad.fab.export import FabArtifacts, export_fab

INTENT_TEXT = (
    "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in, two mounting holes"
)

# KiCad library paths discovered by the Task 1 capability probe.
_KICAD_ROOT = Path(r"C:\Program Files\KiCad\10.0")
_FOOTPRINTS = _KICAD_ROOT / "share" / "kicad" / "footprints"
_SYMBOLS = _KICAD_ROOT / "share" / "kicad" / "symbols"

# (library, footprint, reference, value, position, pad->net)
PARTS: tuple[tuple[str, str, str, str, Point, dict[str, str]], ...] = (
    ("Connector_USB", "USB_C_Receptacle_GCT_USB4125-xx-x_6P_TopMnt_Horizontal",
     "J1", "USB_C_Power", (35.0, 30.0),
     {"A9": "/VCC", "B9": "/VCC", "A12": "/GND", "B12": "/GND",
      "A5": "/CC1", "B5": "/CC2", "SH": "/GND"}),
    ("Resistor_SMD", "R_0805_2012Metric", "R7", "5.1k", (28.0, 45.0),
     {"1": "/CC1", "2": "/GND"}),
    ("Resistor_SMD", "R_0805_2012Metric", "R8", "5.1k", (28.0, 55.0),
     {"1": "/CC2", "2": "/GND"}),
    ("Package_DIP", "DIP-8_W7.62mm", "U1", "NE555", (55.0, 50.0),
     {"1": "/GND", "2": "/TIMING", "3": "/OUT", "4": "/VCC",
      "5": "/GND", "6": "/TIMING", "7": "/DISCH", "8": "/VCC"}),
    ("Resistor_SMD", "R_0805_2012Metric", "R1", "10k", (45.0, 45.0),
     {"1": "/VCC", "2": "/DISCH"}),
    ("Resistor_SMD", "R_0805_2012Metric", "R2", "1k", (45.0, 60.0),
     {"1": "/DISCH", "2": "/TIMING"}),
    ("Capacitor_SMD", "C_0805_2012Metric", "C1", "10uF", (70.0, 65.0),
     {"1": "/TIMING", "2": "/GND"}),
    *(
        ("Resistor_SMD", "R_0805_2012Metric", f"R{i}", "330", (x, 45.0),
         {"1": "/OUT", "2": f"/LED{n}"})
        for n, (i, x) in enumerate(((3, 80.0), (4, 90.0), (5, 100.0), (6, 110.0)), 1)
    ),
    *(
        ("LED_SMD", "LED_0805_2012Metric", f"D{n}", "LED", (x, 35.0),
         {"1": "/GND", "2": f"/LED{n}"})
        for n, x in enumerate((80.0, 90.0, 100.0, 110.0), 1)
    ),
    ("MountingHole", "MountingHole_3.2mm_M3", "H1", "MountingHole",
     (25.0, 25.0), {}),
    ("MountingHole", "MountingHole_3.2mm_M3", "H2", "MountingHole",
     (120.0, 85.0), {}),
)

NETS = (
    "/VCC", "/GND", "/DISCH", "/TIMING", "/OUT",
    "/LED1", "/LED2", "/LED3", "/LED4", "/CC1", "/CC2",
)

# Placed-symbol metadata for schematic authoring (no schematic Python API).
_SYMBOL_FOR = (
    ("U", "Timer", "NE555D"),
    ("J", "Connector", "USB_C_Receptacle_PowerOnly_6P"),
    ("R", "Device", "R"),
    ("C", "Device", "C"),
    ("D", "Device", "LED"),
    ("H", "Mechanical", "MountingHole"),
)


# --------------------------------------------------------------------------- #
# Deterministic stand-in for the LLM design step
# --------------------------------------------------------------------------- #
def pad_point(footprint: str, origin: Point, pad: str) -> Point:
    """Sheet coordinate of a pad of an unrotated library footprint."""
    library, name = footprint.split(":", 1)
    loaded = pcbnew.FootprintLoad(str(_FOOTPRINTS / f"{library}.pretty"), name)
    if loaded is None:
        raise ValueError(f"footprint {footprint!r} not found")
    found = loaded.FindPadByNumber(pad)
    if found is None:
        raise ValueError(f"pad {pad!r} not in {footprint!r}")
    pos = found.GetPosition()
    return (round(origin[0] + pcbnew.ToMM(pos.x), 4),
            round(origin[1] + pcbnew.ToMM(pos.y), 4))


def _parts_by_ref() -> dict[str, tuple[str, Point, dict[str, str]]]:
    return {
        ref: (f"{lib}:{name}", pos, nets)
        for lib, name, ref, _value, pos, nets in PARTS
    }


def _route() -> tuple[list[AddTrack], list[AddVia]]:
    """Deterministic 2-layer route: signal nets on F.Cu, GND on B.Cu."""
    by = _parts_by_ref()
    tracks: list[AddTrack] = []
    vias: list[AddVia] = []

    def pad(ref: str, number: str) -> Point:
        footprint, pos, _ = by[ref]
        return pad_point(footprint, pos, number)

    def path(net: str, points: Sequence[Point], layer: str = "F.Cu") -> None:
        for start, end in zip(points, points[1:]):
            tracks.append(AddTrack(net=net, start=start, end=end, layer=layer))

    def gnd_pad(ref: str, number: str) -> Point:
        point = pad(ref, number)
        # SMD pads need a via to reach the back-side ground trunk. THT pads do not.
        footprint, _pos, _ = by[ref]
        loaded = pcbnew.FootprintLoad(
            str(_FOOTPRINTS / f"{footprint.split(':', 1)[0]}.pretty"),
            footprint.split(":", 1)[1],
        )
        if loaded.FindPadByNumber(number).GetAttribute() == pcbnew.PAD_ATTRIB_SMD:
            vias.append(AddVia(net="/GND", position=point))
        return point

    # /VCC: tie USB-C VBUS pads, feed R1 and the 555's VCC pins.
    path("/VCC", [pad("J1", "A9"), (36.52, 22.0), (33.48, 22.0), pad("J1", "B9")])
    path("/VCC", [pad("J1", "A9"), (36.52, 40.0), (44.088, 40.0), pad("R1", "1")])
    path("/VCC", [(44.088, 40.0), (62.62, 40.0), pad("U1", "8")])
    path("/VCC", [pad("U1", "4"), (50.0, 57.62), (50.0, 40.0)])

    # /CC1 and /CC2: 5.1k pulldowns so a USB-C charger supplies 5 V on VBUS.
    path("/CC1", [pad("J1", "A5"), (34.5, 33.0), (27.088, 33.0), pad("R7", "1")])
    path("/CC2", [pad("J1", "B5"), (35.5, 48.0), (26.5, 48.0), (26.5, 55.0),
                  pad("R8", "1")])

    # /DISCH on B.Cu: the 555's front copper is saturated and pins 1/7 are THT.
    for pin in (("R1", "2"), ("R2", "1")):
        vias.append(AddVia(net="/DISCH", position=pad(*pin)))
    path("/DISCH", [pad("R2", "1"), (42.0, 62.0), (42.0, 48.0), (66.0, 48.0),
                    pad("U1", "7")], layer="B.Cu")
    path("/DISCH", [pad("R1", "2"), (45.9125, 48.0)], layer="B.Cu")

    # /TIMING: trigger pin fed from R2, threshold pin fed from C1, then tie them.
    # F.Cu around the 555 is walled in (/VCC column at x=50, /OUT bus at
    # y=59.5), so the R2 leg crosses under on B.Cu and joins the C1 leg.
    r22 = pad("R2", "2")
    vias.append(AddVia(net="/TIMING", position=r22))
    path("/TIMING", [r22, (r22[0], 63.0), (41.0, 63.0), (41.0, 43.5),
                     (67.0, 43.5), (67.0, 55.08)], layer="B.Cu")
    path("/TIMING", [pad("U1", "2"), (58.0, 52.54), (58.0, 56.0),
                     (64.0, 56.0), (64.0, 55.08), pad("U1", "6")])
    c1 = pad("C1", "1")
    vias.append(AddVia(net="/TIMING", position=c1))
    path("/TIMING", [c1, (c1[0], 55.08), (pad("U1", "6")[0], 55.08),
                     pad("U1", "6")], layer="B.Cu")

    # /OUT: over the top of the 555, then a bus feeding each series resistor.
    bus_x = [pad(f"R{n}", "1")[0] for n in (3, 4, 5, 6)]
    path("/OUT", [pad("U1", "3"), (56.2, 55.08), (56.2, 59.5),
                  (bus_x[-1], 59.5), pad("R6", "1")])
    for ref in ("R3", "R4", "R5"):
        x = pad(ref, "1")[0]
        path("/OUT", [(x, 59.5), pad(ref, "1")])

    # One current-limited LED channel per output: resistor -> LED. The /OUT
    # bus crosses the resistor/LED corridor above y=59.5, so the F.Cu
    # diagonals here clear it.
    for n in range(1, 5):
        path(f"/LED{n}", [pad(f"R{n + 2}", "2"), pad(f"D{n}", "2")])

    # /GND: back-copper trunk with a drop from every ground pad.
    gnd_pads = [gnd_pad("J1", "A12"), gnd_pad("J1", "B12"),
                gnd_pad("R7", "2"), gnd_pad("R8", "2"),
                gnd_pad("U1", "1"), gnd_pad("C1", "2")]
    gnd_pads += [gnd_pad(f"D{n}", "1") for n in range(1, 5)]
    path("/GND", [(28.912, 70.0), (109.05, 70.0)], layer="B.Cu")
    drops = {
        (37.75, 26.92): [(37.75, 26.92), (37.75, 70.0)],
        (32.25, 26.92): [(32.25, 26.92), (32.25, 70.0)],
        (28.912, 45.0): [(28.912, 45.0), (28.912, 70.0)],
        (28.912, 55.0): [(28.912, 55.0), (28.912, 70.0)],
    }
    for points in drops.values():
        path("/GND", points, layer="B.Cu")
    # U1.1 is THT; approach from the left to avoid the other DIP pads.
    path("/GND", [pad("U1", "1"), (53.0, 50.0), (53.0, 70.0)], layer="B.Cu")
    # Pin 5 (control voltage) is bypassed straight to ground.
    path("/GND", [pad("U1", "5"), (62.62, 70.0)], layer="B.Cu")
    path("/GND", [pad("C1", "2"), (70.95, 70.0)], layer="B.Cu")
    for n in range(1, 5):
        x = pad(f"D{n}", "1")[0]
        path("/GND", [(x, 35.0), (x, 70.0)], layer="B.Cu")
    # /GND: USB-C shield pads (THT) drop straight to the trunk.
    for point in _shield_points("J1"):
        path("/GND", [point, (point[0], 70.0)], layer="B.Cu")
    return tracks, vias


def _shield_points(reference: str) -> list[Point]:
    """Sheet coordinates of every shield pad on a footprint (KiCad repeats the number)."""
    footprint, pos, _ = _parts_by_ref()[reference]
    library, name = footprint.split(":", 1)
    loaded = pcbnew.FootprintLoad(str(_FOOTPRINTS / f"{library}.pretty"), name)
    return [
        (round(pos[0] + pcbnew.ToMM(p.GetPosition().x), 4),
         round(pos[1] + pcbnew.ToMM(p.GetPosition().y), 4))
        for p in loaded.Pads()
        if p.GetNumber() == "SH"
    ]


class Stub555Planner:
    """Deterministic design decision layer: the LLM's v1 stand-in."""

    def plan(self, intent: UserIntent) -> list[DesignOp]:
        if intent.description != INTENT_TEXT:
            raise ValueError(f"unexpected intent: {intent.description!r}")
        ops: list[DesignOp] = [
            SetBoardOutline(origin=(20.0, 20.0), width=110.0, height=75.0),
            *(AddNet(name) for name in NETS),
            *(PlaceComponent(
                reference=ref,
                value=value,
                footprint=f"{lib}:{name}",
                position=pos,
                pad_nets=dict(pad_nets),
            ) for lib, name, ref, value, pos, pad_nets in PARTS),
        ]
        tracks, vias = _route()
        ops += tracks
        ops += vias
        return ops


# --------------------------------------------------------------------------- #
# Schematic authoring (KiCad exposes no schematic Python API)
# --------------------------------------------------------------------------- #
def _symbol_block(library: str, name: str) -> str:
    text = (_SYMBOLS / f"{library}.kicad_sym").read_text(encoding="utf-8")
    marker = f'\t(symbol "{name}"'
    start = text.find(marker)
    if start < 0:
        raise ValueError(f"symbol {library}:{name} not found")
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    raise ValueError(f"unbalanced symbol block for {library}:{name}")


def _pin_coordinates(block: str) -> dict[str, Point]:
    """Map pin number -> sheet offset (library Y is inverted on a sheet)."""
    result: dict[str, Point] = {}
    for match in re.finditer(
        r'\(pin\s+\w+\s+\w+\s*\n\s*\(at ([-\d.]+) ([-\d.]+) [-\d.]+\)'
        r'.*?\(number "([^"]+)"',
        block,
        re.S,
    ):
        result[match.group(3)] = (float(match.group(1)), -float(match.group(2)))
    return result


def _pin_names(library: str, name: str) -> dict[str, str]:
    """Map pin number -> pin name, from the library symbol block.

    Pin names carry electrical roles that pin numbers do not (an LED's
    cathode is pin 1 but named "K"), so polarity-sensitive checks key off
    names rather than numbers.
    """
    block = _symbol_block(library, name)
    result: dict[str, str] = {}
    for match in re.finditer(
        r"\(pin\s+\w+\s+\w+\s*\n\s*\(at [-\d.]+ [-\d.]+ [-\d.]+\)"
        '.*?\(name "([^"]+)".*?\(number "([^"]+)',
        block,
        re.S,
    ):
        result[match.group(2)] = match.group(1)
    return result


def _symbol_for_reference(reference: str) -> tuple[str, str]:
    for prefix, library, name in _SYMBOL_FOR:
        if reference.startswith(prefix):
            return library, name
    raise ValueError(f"no schematic symbol mapped for {reference!r}")


def write_schematic(path: Path, project_name: str) -> None:
    """Author a .kicad_sch whose labels reproduce the planned pad nets."""
    root = str(uuid.uuid4())
    placed: list[str] = []
    labels: list[str] = []
    libraries: dict[str, str] = {}

    for library, footprint, reference, value, (x, y), pad_nets in PARTS:
        sym_lib, sym_name = _symbol_for_reference(reference)
        block = libraries.setdefault(
            f"{sym_lib}:{sym_name}", _symbol_block(sym_lib, sym_name)
        )
        pins = _pin_coordinates(block)
        bom_flag = re.search(r"\(in_bom (yes|no)\)", block)
        in_bom = bom_flag.group(1) if bom_flag else "yes"
        pin_lines = "".join(
            f'\t\t(pin "{number}" (uuid "{uuid.uuid4()}"))\n'
            for number in pins
        )
        props = "".join(
            f'\t\t(property "{key}" "{val}"\n\t\t\t(at {x} {y} 0)\n'
            '\t\t\t(show_name no)\n\t\t\t(do_not_autoplace no)\n'
            '\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t)\n'
            '\t\t)\n'
            for key, val in (
                ("Reference", reference),
                ("Value", value),
                ("Footprint", f"{library}:{footprint}"),
                ("Datasheet", ""),
                ("Description", ""),
            )
        )
        placed.append(
            "\t(symbol\n"
            f'\t\t(lib_id "{sym_lib}:{sym_name}")\n'
            f"\t\t(at {x} {y} 0)\n\t\t(unit 1)\n\t\t(body_style 1)\n"
            "\t\t(exclude_from_sim no)\n" + f"\t\t(in_bom {in_bom})\n" + "\t\t(on_board yes)\n"
            "\t\t(in_pos_files yes)\n\t\t(dnp no)\n\t\t(fields_autoplaced yes)\n"
            f'\t\t(uuid "{uuid.uuid4()}")\n'
            + props + pin_lines
            + "\t\t(instances\n"
            f'\t\t\t(project "{project_name}"\n'
            f'\t\t\t\t(path "/{root}"\n'
            f'\t\t\t\t\t(reference "{reference}")\n\t\t\t\t\t(unit 1)\n'
            "\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n"
        )
        for number, net in pad_nets.items():
            if number not in pins:
                raise ValueError(f"pin {number} missing from {sym_lib}:{sym_name}")
            dx, dy = pins[number]
            labels.append(
                f'\t(label "{net.lstrip("/")}"\n'
                f"\t\t(at {x + dx} {y + dy} 0)\n"
                "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n"
                '\t\t\t(justify left bottom)\n\t\t)\n'
                f'\t\t(uuid "{uuid.uuid4()}")\n\t)\n'
            )

    lib_blocks = []
    for key, block in sorted(libraries.items()):
        lib_blocks.append(block.replace(f'(symbol "{block.split(chr(34))[1]}"',
                                        f'(symbol "{key}"', 1))
    path.write_text(
        "(kicad_sch\n\t(version 20260306)\n\t(generator \"ai-kicad\")\n"
        '\t(generator_version "10.0")\n'
        f'\t(uuid "{root}")\n\t(paper "A4")\n'
        "\t(lib_symbols\n" + "\n".join(lib_blocks) + "\n\t)\n"
        + "".join(placed) + "".join(labels)
        + '\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n)\n',
        encoding="utf-8",
    )


# --------------------------------------------------------------------------- #
# Pipeline: intent -> design -> DRC -> user approval -> fab files
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AcceptanceResult:
    board: Path
    schematic: Path
    violations: int
    unconnected: int
    parity: int
    artifacts: FabArtifacts


def run_acceptance_pipeline(intent_text: str, workspace: Path) -> AcceptanceResult:
    """Wire the design loop, DRC gate and approval-gated fab export together."""
    intent = UserIntent(intent_text)
    board = workspace / "flasher.kicad_pcb"
    schematic = workspace / "flasher.kicad_sch"

    # 1. The agent decides the design and applies it to a real KiCad project.
    project = KicadProject(board)
    design = run_design_loop(intent, project, Stub555Planner())
    project.save()
    write_schematic(schematic, project_name="flasher")
    if not design.applied.components:
        raise RuntimeError("agent produced no components")

    # 2. The DRC gate sees the current design, including schematic parity.
    drc: DRCReport = run_drc(project)
    if not canExport(drc):
        raise RuntimeError(
            f"DRC blocked export: {len(drc.violations)} violations, "
            f"{len(drc.unconnected_items)} unconnected, "
            f"{len(drc.schematic_parity)} parity issues"
        )

    # 3. The user reviews the design and issues an approval out of band.
    approval = issue_approval(project)

    # 4. Fab export consumes both the clean DRC report and the approval.
    artifacts = export_fab(project, approval)
    return AcceptanceResult(
        board=board,
        schematic=schematic,
        violations=len(drc.violations),
        unconnected=len(drc.unconnected_items),
        parity=len(drc.schematic_parity),
        artifacts=artifacts,
    )


@unittest.skipUnless(pcbnew is not None, "requires KiCad's bundled Python")
class EndToEndAcceptance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name)
        env = patch.dict(
            os.environ, {"AI_KICAD_APPROVAL_SECRET": "acceptance-test-secret"}
        )
        env.start()
        self.addCleanup(env.stop)

    def test_555_flasher_end_to_end(self) -> None:
        result = run_acceptance_pipeline(INTENT_TEXT, self.workspace)

        # Real KiCad project, saved and reloadable.
        self.assertTrue(result.board.is_file())
        self.assertTrue(result.board.with_suffix(".kicad_pro").is_file())
        board = pcbnew.LoadBoard(str(result.board))
        refs = sorted(fp.GetReference() for fp in board.GetFootprints())
        self.assertEqual(
            refs, sorted(["J1", "U1", "C1"] + [f"R{i}" for i in range(1, 9)]
                         + [f"D{i}" for i in range(1, 5)] + ["H1", "H2"])
        )
        pin_nets = {
            f"{fp.GetReference()}.{pad.GetNumber()}": pad.GetNetname()
            for fp in board.GetFootprints()
            for pad in fp.Pads()
            if pad.GetNetname()
        }
        # Standard 555 astable topology: R1/R2/C1 on pins 7/2/6, output on pin 3.
        self.assertEqual(pin_nets["U1.7"], "/DISCH")
        self.assertEqual(pin_nets["U1.2"], "/TIMING")
        self.assertEqual(pin_nets["U1.6"], "/TIMING")
        self.assertEqual(pin_nets["U1.3"], "/OUT")
        self.assertEqual(pin_nets["U1.4"], "/VCC")
        self.assertEqual(pin_nets["U1.8"], "/VCC")
        self.assertEqual(pin_nets["U1.1"], "/GND")
        # Four independent, current-limited LED channels on the 555 output.
        # Polarity is pinned by symbol pin name: the driven net must land on
        # the LED's anode and ground on its cathode, or the board is DRC-clean
        # and dead.
        led_pins = _pin_names("Device", "LED")
        led_anode = next(num for num, nm in led_pins.items() if nm == "A")
        led_cathode = next(num for num, nm in led_pins.items() if nm == "K")
        for n in range(1, 5):
            self.assertEqual(pin_nets[f"R{n + 2}.1"], "/OUT")
            self.assertEqual(pin_nets[f"R{n + 2}.2"], f"/LED{n}")
            self.assertEqual(pin_nets[f"D{n}.{led_anode}"], f"/LED{n}")
            self.assertEqual(pin_nets[f"D{n}.{led_cathode}"], "/GND")
        # USB-C power input with CC pulldowns and two mounting holes.
        self.assertEqual(pin_nets["J1.A9"], "/VCC")
        self.assertEqual(pin_nets["J1.B9"], "/VCC")
        self.assertEqual(pin_nets["J1.A12"], "/GND")
        self.assertEqual(pin_nets["J1.A5"], "/CC1")
        self.assertEqual(pin_nets["J1.B5"], "/CC2")
        self.assertEqual(pin_nets["R7.2"], "/GND")
        self.assertEqual(pin_nets["R8.2"], "/GND")
        self.assertIn("H1", refs)
        self.assertIn("H2", refs)
        self.assertGreater(len(board.GetTracks()), 40)

        # DRC gate passed with zero findings in every gating section.
        self.assertEqual((result.violations, result.unconnected, result.parity),
                         (0, 0, 0))

        # Fab artifacts are complete and non-empty on disk.
        self.assertTrue(result.artifacts.complete)
        self.assertTrue(all(p.is_file() and p.stat().st_size > 0
                            for p in result.artifacts.all_files))
        self.assertTrue(result.artifacts.gerbers)
        self.assertTrue(result.artifacts.drill)
        bom = result.artifacts.bom.read_text(encoding="utf-8", errors="replace")
        for reference in ("U1", "J1", "D1", "D2", "D3", "D4"):
            self.assertIn(reference, bom)


if __name__ == "__main__":
    unittest.main()
