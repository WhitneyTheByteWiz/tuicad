"""E2 Control Board (refrigeration/HVAC controller) deterministic planner.

Board class drawn from the attached "e2 cintrol board drawing.png":

- U1: MC68EC030 microprocessor (40-pin DIP) — logic CPU
- Temperature sensing: RT6/RT7/RT11/RT12 NTC thermistors to MCU ADC
- Pressure/flow inputs: liquid pressure, high pressure, switch pressure
- Outputs: compressor contactor, expansion valve, fan, defrost, liquid-line valve
- Three-phase power input on J1; field connectors on the right edge
- 2-layer board: F.Cu signals, B.Cu ground trunk

This is a deterministic board-class planner: it settles the design decisions itself rather than deferring to the calling agent. Every circuit decision
(topology, parts, values, placement, routing) is script-specified here, not
decided by an AI.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from tuicad.design.apply import ProjectHandle
from tuicad.design.drc import run_drc
from tuicad.design.ops import (
    AddNet,
    AddTrack,
    AddVia,
    DesignOp,
    PlaceComponent,
    Point,
    SetBoardOutline,
    UserIntent,
)
from tuicad.design.apply import find_footprint_library_dir, find_symbol_library_dir

# Library locations are discovered per platform (KICAD_FOOTPRINT_DIR /
# KICAD_SYMBOL_DIR / KICAD_SHARE_DIR override); see design/apply.py.
def _footprints() -> Path:
    return find_footprint_library_dir()


def _symbols() -> Path:
    return find_symbol_library_dir()

# (library, footprint, reference, value, position, pad->net)
PARTS: tuple[tuple[str, str, str, str, Point, dict[str, str]], ...] = (
    # --- Mounting holes (4x M3 corners) -----------------------------------
    ("MountingHole", "MountingHole_3.2mm_M3_Pad", "H1", "MountingHole", (12.0, 12.0), {}),
    ("MountingHole", "MountingHole_3.2mm_M3_Pad", "H2", "MountingHole", (158.0, 12.0), {}),
    ("MountingHole", "MountingHole_3.2mm_M3_Pad", "H3", "MountingHole", (12.0, 98.0), {}),
    ("MountingHole", "MountingHole_3.2mm_M3_Pad", "H4", "MountingHole", (158.0, 98.0), {}),

    # --- Three-phase power input: J1, 3-pos Phoenix MSTB 5.08 mm ----------
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_3-G-5,08_1x03_P5.08mm_Horizontal",
     "J1", "MSTB 3x5.08", (14.0, 100.0),
     {"1": "/L1", "2": "/L2", "3": "/L3"}),

    # --- MCU: MC68EC030, DIP-40 ------------------------------------------
    ("Package_DIP", "DIP-40_W15.24mm", "U1", "MC68EC030", (85.0, 56.0),
     {"1": "/GND", "2": "/CLK", "3": "/RESET", "8": "/TEMP_RT6",
      "9": "/TEMP_RT7", "10": "/TEMP_RT11", "11": "/TEMP_RT12",
      "14": "/VCC_5V", "16": "/GND", "20": "/LIQUID_PRESSURE",
      "21": "/HIGH_PRESSURE", "22": "/SWITCH_PRESSURE",
      "30": "/COMP_DRIVE", "31": "/FAN_CTRL", "32": "/DEFROST",
      "33": "/EXV", "34": "/LIQUID_LINE_VALVE"}),

    # --- Crystal oscillator near MCU -------------------------------------
    ("Crystal", "Crystal_AT310_D3.0mm_L10.0mm_Horizontal", "X1", "10 MHz", (56.0, 44.0),
     {"1": "/CLK", "2": "/GND"}),

    # --- Decoupling caps near MCU power pins ------------------------------
    ("Capacitor_SMD", "C_0805_2012Metric", "C1", "100nF", (96.0, 50.0),
     {"1": "/VCC_5V", "2": "/GND"}),
    ("Capacitor_SMD", "C_0805_2012Metric", "C2", "100nF", (96.0, 62.0),
     {"1": "/VCC_5V", "2": "/GND"}),

    # --- Reset pull-up ----------------------------------------------------
    ("Resistor_SMD", "R_0805_2012Metric", "R1", "10k", (72.0, 42.0),
     {"1": "/VCC_5V", "2": "/RESET"}),

    # --- NTC temperature sensors -----------------------------------------
    ("Resistor_SMD", "R_0805_2012Metric", "RT6", "10k NTC", (24.0, 28.0),
     {"1": "/VCC_5V", "2": "/TEMP_RT6"}),
    ("Resistor_SMD", "R_0805_2012Metric", "RT7", "10k NTC", (24.0, 44.0),
     {"1": "/VCC_5V", "2": "/TEMP_RT7"}),
    ("Resistor_SMD", "R_0805_2012Metric", "RT11", "10k NTC", (24.0, 60.0),
     {"1": "/VCC_5V", "2": "/TEMP_RT11"}),
    ("Resistor_SMD", "R_0805_2012Metric", "RT12", "10k NTC", (24.0, 76.0),
     {"1": "/VCC_5V", "2": "/TEMP_RT12"}),

    # --- Right-edge field connectors (2-pos Phoenix MSTB 5.08 mm) --------
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J21", "MSTB 2x5.08", (158.0, 6.0), {"1": "/HIGH_PRESSURE", "2": "/GND"}),
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J42", "MSTB 2x5.08", (158.0, 18.0), {"1": "/SWITCH_PRESSURE", "2": "/GND"}),
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J3", "MSTB 2x5.08", (158.0, 30.0), {"1": "/COMP_DRIVE", "2": "/GND"}),
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J4", "MSTB 2x5.08", (158.0, 42.0), {"1": "/EXV", "2": "/GND"}),
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J5", "MSTB 2x5.08", (158.0, 54.0), {"1": "/LIQUID_PRESSURE", "2": "/GND"}),
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J6", "MSTB 2x5.08", (158.0, 66.0), {"1": "/DEFROST", "2": "/GND"}),
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J8", "MSTB 2x5.08", (158.0, 90.0), {"1": "/LIQUID_LINE_VALVE", "2": "/GND"}),
    ("Connector_Phoenix_MSTB",
     "PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal",
     "J9", "MSTB 2x5.08", (158.0, 102.0), {"1": "/FAN_CTRL", "2": "/GND"}),
)

NETS = (
    "/VCC_5V", "/GND", "/CLK", "/RESET",
    "/TEMP_RT6", "/TEMP_RT7", "/TEMP_RT11", "/TEMP_RT12",
    "/LIQUID_PRESSURE", "/HIGH_PRESSURE", "/SWITCH_PRESSURE",
    "/COMP_DRIVE", "/FAN_CTRL", "/DEFROST", "/EXV", "/LIQUID_LINE_VALVE",
    "/LIVE_LINE_IN", "/L1", "/L2", "/L3",
)

# Placed-symbol metadata for schematic authoring.
_SYMBOL_FOR = (
    ("U", "CPU_NXP_68000", "MC68000P"),
    ("J", "Connector_Generic", "Conn_01x02"),
    ("H", "Mechanical", "MountingHole"),
    ("X", "Device", "Crystal"),
    ("C", "Device", "C"),
    ("R", "Device", "R"),
    ("RT", "Device", "R"),
)


class E2ControlPlanner:
    """Deterministic design decision layer for the E2 Control Board."""

    def plan(self, intent: UserIntent) -> list[DesignOp]:
        ops: list[DesignOp] = [
            SetBoardOutline(origin=(0.0, 0.0), width=170.0, height=110.0),
            *(AddNet(name) for name in NETS),
        ]
        ops += [
            PlaceComponent(
                reference=ref, value=value, footprint=f"{lib}:{name}",
                position=pos, pad_nets=dict(pad_nets),
            )
            for lib, name, ref, value, pos, pad_nets in PARTS
        ]
        tracks, vias = _route()
        ops += tracks
        ops += vias
        return ops


def pad_point(footprint: str, origin: Point, pad: str) -> Point:
    """Sheet coordinate of a pad of an unrotated library footprint."""
    import pcbnew
    library, name = footprint.split(":", 1)
    loaded = pcbnew.FootprintLoad(str(_footprints() / f"{library}.pretty"), name)
    if loaded is None:
        raise ValueError(f"footprint {footprint!r} not found")
    found = loaded.FindPadByNumber(pad)
    if found is None:
        raise ValueError(f"pad {pad!r} not in {footprint!r}")
    pos = found.GetPosition()
    return (round(origin[0] + pcbnew.ToMM(pos.x), 4),
            round(origin[1] + pcbnew.ToMM(pos.y), 4))


def _pad_attr_smd(footprint: str, pad: str) -> bool:
    import pcbnew
    library, name = footprint.split(":", 1)
    loaded = pcbnew.FootprintLoad(str(_footprints() / f"{library}.pretty"), name)
    return loaded.FindPadByNumber(pad).GetAttribute() == pcbnew.PAD_ATTRIB_SMD


def _route() -> tuple[list[AddTrack], list[AddVia]]:
    """Deterministic 2-layer route (short outward stubs + unique lanes).

    Each net-end: pad -> short F.Cu horizontal stub at pad_y outward to a
    unique via column -> F.Cu vertical to the net's unique B.Cu lane_y ->
    via -> B.Cu lane.  lane_y is chosen near the two pad y's (unique per net,
    so B.Cu lanes never cross).  Columns are dense (every 2 mm) and chosen
    nearest-free on the pad's side of the board, reusing a column only when
    vertical spans don't overlap, so F.Cu verticals never cross and stubs are
    short (minimising any crossing window).  Connector GND pads and X1 pad 2
    tie to the /GND trunk with a short B.Cu vertical at the connector/X1 x
    (clear edge positions, no adjacent pad), avoiding the same-y stub
    collision of connector pad-1/pad-2 pairs.
    """
    import pcbnew
    by = {}
    for lib, name, ref, _value, pos, pad_nets in PARTS:
        by[ref] = (f"{lib}:{name}", pos, pad_nets)

    tracks: list[AddTrack] = []
    vias: list[AddVia] = []

    def pad(ref: str, number: str) -> Point:
        footprint, pos, _ = by[ref]
        return pad_point(footprint, pos, number)

    # via columns every 2 mm, left of U1 (26-82) and right of U1 (106-168);
    # each tracks the vertical spans already placed at that column.
    _columns: dict[float, list[tuple[float, float]]] = {}
    for c in list(range(26, 84, 2)) + list(range(106, 170, 2)):
        _columns[float(c)] = []
    _lane_y = [8.0]
    _lane_used: list[float] = []

    def next_col(point_x: float, y0: float, y1: float) -> float:
        lo, hi = sorted((y0, y1))
        side = point_x <= 90.0
        candidates = sorted(
            c for c in _columns if (c <= 90.0) == side)
        # nearest column to the pad first, then any with a free span.
        for c in sorted(candidates, key=lambda c: abs(c - point_x)):
            if all(hi < a or lo > b for a, b in _columns[c]):
                _columns[c].append((lo, hi))
                return c
        for c, spans in _columns.items():
            if (c <= 90.0) == side and all(
                    hi < a or lo > b for a, b in spans):
                spans.append((lo, hi))
                return c
        raise RuntimeError(
            f"no free via column for span {y0}->{y1} side={side}")

    def next_lane_y(near_y: float) -> float:
        # pick a unique lane row within 30 mm of near_y, on a 7 mm grid.
        base = round(near_y / 7.0) * 7.0
        for k in range(0, 60):
            for sign in (+1, -1):
                v = base + sign * k * 7.0
                if 4.0 <= v <= 106.0 and all(abs(v - u) > 3.5
                                            for u in _lane_used):
                    _lane_used.append(v)
                    return v
        v = _lane_y[0]
        _lane_y[0] += 7.0
        _lane_used.append(v)
        return v

    def end(net: str, point: Point, lane_y: float) -> float:
        """pad -> short outward F.Cu stub -> F.Cu vertical to lane_y -> via."""
        x, y = point
        vx = next_col(x, y, lane_y)
        stub_end = (vx, y)
        tracks.append(AddTrack(net=net, start=point, end=stub_end,
                               layer="F.Cu"))
        tracks.append(AddTrack(net=net, start=stub_end, end=(vx, lane_y),
                               layer="F.Cu"))
        vias.append(AddVia(net=net, position=(vx, lane_y)))
        return vx

    def lane(net: str, x0: float, x1: float, lane_y: float) -> None:
        tracks.append(AddTrack(net=net, start=(x0, lane_y), end=(x1, lane_y),
                               layer="B.Cu"))

    def sig(net: str, src: Point, dst: Point) -> None:
        near_y = (src[1] + dst[1]) / 2.0
        lane_y = next_lane_y(near_y)
        vx1 = end(net, src, lane_y)
        vx2 = end(net, dst, lane_y)
        lane(net, min(vx1, vx2), max(vx1, vx2), lane_y)

    # ------------------------------------------------------------------ #
    # /GND trunk y=70 + /VCC_5V trunk y=88 (full-width B.Cu rails).        #
    # ------------------------------------------------------------------ #
    lane("/GND", 12.0, 158.0, 70.0)
    lane("/VCC_5V", 20.0, 106.0, 88.0)

    def rail(net: str, ref: str, num: str, lane_y: float,
             trunk_x0: float, trunk_x1: float) -> None:
        p = pad(ref, num)
        lo, hi = sorted((p[1], lane_y))
        chosen = None
        for c in sorted(_columns):
            if not (trunk_x0 <= c <= trunk_x1):
                continue
            if all(hi < a or lo > b for a, b in _columns[c]):
                chosen = c
                _columns[c].append((lo, hi))
                break
        if chosen is None:
            chosen = (trunk_x0 + trunk_x1) / 2.0
        vx = chosen
        tracks.append(AddTrack(net=net, start=p, end=(vx, p[1]),
                               layer="F.Cu"))
        tracks.append(AddTrack(net=net, start=(vx, p[1]), end=(vx, lane_y),
                               layer="F.Cu"))
        vias.append(AddVia(net=net, position=(vx, lane_y)))
        # trunk already spans the full rail row; the via lands on it.

    # /VCC_5V loads.
    for ref, num in (("U1", "14"), ("R1", "1"), ("RT6", "1"), ("RT7", "1"),
                     ("RT11", "1"), ("RT12", "1"), ("C1", "1"), ("C2", "1")):
        rail("/VCC_5V", ref, num, 88.0, 20.0, 106.0)
    # /GND loads.
    for ref, num in (("U1", "1"), ("U1", "16"), ("X1", "2"),
                     ("C1", "2"), ("C2", "2")):
        rail("/GND", ref, num, 70.0, 12.0, 158.0)
    for conn in ("J21", "J42", "J3", "J4", "J5", "J6", "J8", "J9"):
        rail("/GND", conn, "2", 70.0, 12.0, 158.0)

    # ------------------------------------------------------------------ #
    # Signal nets, one B.Cu lane each (unique y near the pads).           #
    # ------------------------------------------------------------------ #
    sig("/CLK", pad("X1", "1"), pad("U1", "2"))
    sig("/RESET", pad("R1", "2"), pad("U1", "3"))
    sig("/TEMP_RT6", pad("RT6", "2"), pad("U1", "8"))
    sig("/TEMP_RT7", pad("RT7", "2"), pad("U1", "9"))
    sig("/TEMP_RT11", pad("RT11", "2"), pad("U1", "10"))
    sig("/TEMP_RT12", pad("RT12", "2"), pad("U1", "11"))
    sig("/LIQUID_PRESSURE", pad("J5", "1"), pad("U1", "20"))
    sig("/HIGH_PRESSURE", pad("J21", "1"), pad("U1", "21"))
    sig("/SWITCH_PRESSURE", pad("J42", "1"), pad("U1", "22"))
    sig("/COMP_DRIVE", pad("U1", "30"), pad("J3", "1"))
    sig("/EXV", pad("U1", "33"), pad("J4", "1"))
    sig("/DEFROST", pad("U1", "32"), pad("J6", "1"))
    sig("/LIQUID_LINE_VALVE", pad("U1", "34"), pad("J8", "1"))
    sig("/FAN_CTRL", pad("U1", "31"), pad("J9", "1"))

    return tracks, vias


# --------------------------------------------------------------------------- #
# Schematic authoring (KiCad exposes no schematic Python API)
# --------------------------------------------------------------------------- #
def _symbol_block(library: str, name: str) -> str:
    text = (_symbols() / f"{library}.kicad_sym").read_text(encoding="utf-8")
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
    import re
    result: dict[str, Point] = {}
    for match in re.finditer(
        r'\(pin\s+\w+\s+\w+\s*\n\s*\(at ([-\d.]+) ([-\d.]+) [-\d.]+\)'
        r'.*?\(number "([^"]+)"',
        block, re.S,
    ):
        result[match.group(3)] = (float(match.group(1)), -float(match.group(2)))
    return result


def _symbol_for_reference(reference: str) -> tuple[str, str]:
    if reference == "J1":
        return "Connector_Generic", "Conn_01x03"
    for prefix, library, name in _SYMBOL_FOR:
        if reference.startswith(prefix):
            return library, name
    raise ValueError(f"no schematic symbol mapped for {reference!r}")


def write_schematic(path: Path, project_name: str) -> None:
    """Author a .kicad_sch whose labels reproduce the planned pad nets."""
    import re, uuid
    root = str(uuid.uuid4())
    placed: list[str] = []
    labels: list[str] = []
    libraries: dict[str, str] = {}

    for library, footprint, reference, value, (x, y), pad_nets in PARTS:
        sym_lib, sym_name = _symbol_for_reference(reference)
        block = libraries.setdefault(
            f"{sym_lib}:{sym_name}", _symbol_block(sym_lib, sym_name))
        pins = _pin_coordinates(block)
        bom_flag = re.search(r"\(in_bom (yes|no)\)", block)
        in_bom = bom_flag.group(1) if bom_flag else "yes"
        pin_lines = "".join(
            f'\t\t(pin "{number}" (uuid "{uuid.uuid4()}"))\n' for number in pins)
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
            ))
        placed.append(
            "\t(symbol\n"
            f'\t\t(lib_id "{sym_lib}:{sym_name}")\n'
            f"\t\t(at {x} {y} 0)\n\t\t(unit 1)\n\t\t(body_style 1)\n"
            "\t\t(exclude_from_sim no)\n" + f"\t\t(in_bom {in_bom})\n"
            "\t\t(on_board yes)\n\t\t(in_pos_files yes)\n\t\t(dnp no)\n"
            "\t\t(fields_autoplaced yes)\n" + f'\t\t(uuid "{uuid.uuid4()}")\n'
            + props + pin_lines
            + "\t\t(instances\n"
            f'\t\t\t(project "{project_name}"\n'
            f'\t\t\t\t(path "/{root}"\n'
            f'\t\t\t\t\t(reference "{reference}")\n\t\t\t\t\t(unit 1)\n'
            "\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n")
        for number, net in pad_nets.items():
            if number not in pins:
                raise ValueError(f"pin {number} missing from {sym_lib}:{sym_name}")
            dx, dy = pins[number]
            labels.append(
                f'\t(label "{net.lstrip("/")}"\n'
                f"\t\t(at {x + dx} {y + dy} 0)\n"
                "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n"
                '\t\t\t(justify left bottom)\n\t\t)\n'
                f'\t\t(uuid "{uuid.uuid4()}")\n\t)\n')

    lib_blocks = []
    for key, block in sorted(libraries.items()):
        first_quote = block.split(chr(34))[1]
        lib_blocks.append(block.replace(f'(symbol "{first_quote}"',
                                        f'(symbol "{key}"', 1))
    path.write_text(
        "(kicad_sch\n\t(version 20260306)\n\t(generator \"tuicad\")\n"
        '\t(generator_version "10.0")\n' + f'\t(uuid "{root}")\n\t(paper "A4")\n'
        "\t(lib_symbols\n" + "\n".join(lib_blocks) + "\n\t)\n"
        + "".join(placed) + "".join(labels)
        + '\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n)\n',
        encoding="utf-8",
    )


__all__ = ["E2ControlPlanner", "write_schematic", "PARTS", "NETS"]
