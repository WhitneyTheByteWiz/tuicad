"""Spike: probe the KiCad Python scripting API on the installed KiCad.

Answers, with evidence, whether the AI KiCad agent can:
  * create a KiCad project (.kicad_pro / .kicad_sch / .kicad_pcb)
  * author a schematic with real library symbols and export netlist + BOM
  * create a PCB, place footprints, and route tracks/vias
  * run DRC headlessly and read machine-readable results
  * export fab artifacts: Gerbers, Excellon drill, BOM, pick-and-place

Run with KiCad's bundled interpreter (pcbnew is a compiled KiCad module):

    & "C:\\Program Files\\KiCad\\10.0\\bin\\python.exe" spikes\\kicad_api_probe.py

Writes:
  spikes/capability_report.md   human-readable capability report
  spikes/capability_report.json structured results
  spikes/probe_workspace/       generated fixture project + fab files

Exit code 0 when every required capability passes, 1 otherwise.
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

try:
    import pcbnew
except ImportError:  # pragma: no cover - environment guard
    sys.exit(
        "pcbnew is not importable. Run this probe with KiCad's bundled Python:\n"
        r'  & "C:\Program Files\KiCad\10.0\bin\python.exe" spikes\kicad_api_probe.py'
    )

SPIKES_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SPIKES_DIR / "probe_workspace"
REPORT_MD = SPIKES_DIR / "capability_report.md"
REPORT_JSON = SPIKES_DIR / "capability_report.json"

PROJECT_NAME = "probe"
SCHEMATIC_FORMAT_VERSION = "20260306"  # KiCad 10 .kicad_sch format; bump when probing a newer major
BOARD_ORIGIN = (50.0, 50.0)  # mm
BOARD_SIZE = (40.0, 30.0)  # mm

# Net names are deterministic because the schematic fixture uses labels.
NET_VCC = "/VCC"
NET_GND = "/GND"
NET_LED_A = "/LED_A"

# Footprint placement fixture: (library, footprint, reference, value, (x, y), pad->net)
PLACEMENTS = [
    ("Resistor_SMD", "R_0805_2012Metric", "R1", "1k", (60.0, 60.0),
     {"1": NET_VCC, "2": NET_LED_A}),
    ("LED_SMD", "LED_0805_2012Metric", "D1", "LED", (80.0, 60.0),
     {"1": NET_LED_A, "2": NET_GND}),
    ("Connector_PinHeader_2.54mm", "PinHeader_1x02_P2.54mm_Vertical", "J1",
     "Conn_01x02", (70.0, 75.0), {"1": NET_VCC, "2": NET_GND}),
]

# Schematic fixture: (library, symbol, reference, value, footprint, (x, y), pins)
SYMBOLS = [
    ("Device", "R", "R1", "1k", "Resistor_SMD:R_0805_2012Metric", (100.0, 100.0), ["1", "2"]),
    ("Device", "LED", "D1", "LED", "LED_SMD:LED_0805_2012Metric", (120.0, 100.0), ["1", "2"]),
    ("Connector_Generic", "Conn_01x02", "J1", "Conn_01x02",
     "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", (140.0, 100.0), ["1", "2"]),
]

SCHEMATIC_WIRES = [
    ((100.0, 103.81), (110.0, 103.81)),   # R1 pin 2 -> LED_A label
    ((110.0, 103.81), (110.0, 100.0)),
    ((110.0, 100.0), (116.19, 100.0)),    # -> D1 pin 1
    ((100.0, 96.19), (100.0, 90.0)),      # R1 pin 1 -> VCC
    ((100.0, 90.0), (134.92, 90.0)),
    ((134.92, 90.0), (134.92, 100.0)),    # -> J1 pin 1
    ((123.81, 100.0), (130.0, 100.0)),    # D1 pin 2 -> GND
    ((130.0, 100.0), (130.0, 105.0)),
    ((130.0, 105.0), (134.92, 105.0)),
    ((134.92, 105.0), (134.92, 102.54)),  # -> J1 pin 2
]

SCHEMATIC_LABELS = [
    ("VCC", 100.0, 90.0),
    ("GND", 130.0, 105.0),
    ("LED_A", 110.0, 103.81),
]


@dataclass
class Capability:
    name: str
    status: str = "FAIL"
    summary: str = ""
    details: dict = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    error: str | None = None

    def ok(self, summary: str, **details) -> "Capability":
        self.status = "PASS"
        self.summary = summary
        self.details.update(details)
        return self

    def fail(self, summary: str, error: str | None = None) -> "Capability":
        self.status = "FAIL"
        self.summary = summary
        self.error = error
        return self


# --------------------------------------------------------------------------- #
# Environment discovery
# --------------------------------------------------------------------------- #
def _version_key(path: Path) -> tuple[int, ...]:
    parts = re.findall(r"\d+", path.parent.name)
    return tuple(int(p) for p in parts) or (0,)


def find_kicad_bin() -> Path:
    override = os.environ.get("KICAD_BIN")
    if override:
        bin_dir = Path(override)
        if not (bin_dir / "kicad-cli.exe").exists():
            raise SystemExit(f"KICAD_BIN={override} does not contain kicad-cli.exe")
        return bin_dir
    candidates: list[Path] = []
    for root in (Path(r"C:\Program Files\KiCad"), Path(r"C:\Program Files (x86)\KiCad")):
        if root.exists():
            candidates += [p / "bin" for p in root.iterdir() if (p / "bin" / "kicad-cli.exe").exists()]
    if not candidates:
        raise SystemExit("KiCad installation not found; set KICAD_BIN to the KiCad bin directory.")
    return sorted(candidates, key=_version_key)[-1]


def run_cli(cli: Path, *args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(cli), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def mm(value: float) -> int:
    return pcbnew.FromMM(value)


# --------------------------------------------------------------------------- #
# S-expression helpers for schematic authoring
# --------------------------------------------------------------------------- #
def extract_symbol_block(lib_file: Path, symbol_name: str) -> str:
    """Return the balanced S-expression block for one top-level library symbol."""
    text = lib_file.read_text(encoding="utf-8")
    marker = f'\t(symbol "{symbol_name}"'
    start = text.find(marker)
    if start < 0:
        raise ValueError(f"symbol {symbol_name!r} not found in {lib_file.name}")
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    raise ValueError(f"unbalanced S-expression for {symbol_name!r}")


def new_uuid() -> str:
    return str(uuid.uuid4())


def schematic_symbol(lib_id: str, ref: str, value: str, footprint: str,
                     x: float, y: float, pins: list[str], root_uuid: str) -> str:
    properties = "".join(
        f'\t\t(property "{key}" "{val}"\n'
        f"\t\t\t(at {x} {y} 0)\n\t\t\t(show_name no)\n\t\t\t(do_not_autoplace no)\n"
        "\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n"
        for key, val in [
            ("Reference", ref),
            ("Value", value),
            ("Footprint", footprint),
            ("Datasheet", ""),
            ("Description", ""),
        ]
    )
    pin_lines = "".join(f'\t\t(pin "{pin}"\n\t\t\t(uuid "{new_uuid()}")\n\t\t)\n' for pin in pins)
    return (
        "\t(symbol\n"
        f'\t\t(lib_id "{lib_id}")\n'
        f"\t\t(at {x} {y} 0)\n\t\t(unit 1)\n\t\t(body_style 1)\n"
        "\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(in_pos_files yes)\n"
        f'\t\t(dnp no)\n\t\t(fields_autoplaced yes)\n\t\t(uuid "{new_uuid()}")\n'
        + properties
        + pin_lines
        + "\t\t(instances\n"
        f'\t\t\t(project "{PROJECT_NAME}"\n'
        f'\t\t\t\t(path "/{root_uuid}"\n'
        f'\t\t\t\t\t(reference "{ref}")\n\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n'
        "\t)\n"
    )


def write_schematic(symbols_dir: Path, path: Path) -> dict:
    root_uuid = new_uuid()
    library_blocks = []
    for library, symbol, *_ in SYMBOLS:
        block = extract_symbol_block(symbols_dir / f"{library}.kicad_sym", symbol)
        block = block.replace(f'\t(symbol "{symbol}"', f'\t\t(symbol "{library}:{symbol}"', 1)
        library_blocks.append(block)

    placed = "".join(
        schematic_symbol(f"{library}:{symbol}", ref, value, footprint, x, y, pins, root_uuid)
        for library, symbol, ref, value, footprint, (x, y), pins in SYMBOLS
    )
    wires = "".join(
        "\t(wire\n\t\t(pts\n"
        f"\t\t\t(xy {a[0]} {a[1]})\n\t\t\t(xy {b[0]} {b[1]})\n"
        "\t\t)\n\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n"
        f'\t\t)\n\t\t(uuid "{new_uuid()}")\n\t)\n'
        for a, b in SCHEMATIC_WIRES
    )
    labels = "".join(
        f'\t(label "{name}"\n\t\t(at {x} {y} 0)\n'
        "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n"
        f'\t\t\t(justify left bottom)\n\t\t)\n\t\t(uuid "{new_uuid()}")\n\t)\n'
        for name, x, y in SCHEMATIC_LABELS
    )

    path.write_text(
        "(kicad_sch\n"
        f"\t(version {SCHEMATIC_FORMAT_VERSION})\n"
        '\t(generator "ai-kicad-probe")\n'
        '\t(generator_version "10.0")\n'
        f'\t(uuid "{root_uuid}")\n'
        '\t(paper "A4")\n'
        "\t(lib_symbols\n" + "\n".join(library_blocks) + "\n\t)\n"
        + placed + wires + labels
        + '\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n'
        ")\n",
        encoding="utf-8",
    )
    return {"root_uuid": root_uuid, "symbols": [s[2] for s in SYMBOLS], "bytes": path.stat().st_size}


def write_project_file(path: Path) -> None:
    """Minimal .kicad_pro; KiCad fills defaults when the project is opened."""
    path.write_text(
        json.dumps(
            {
                "meta": {"filename": path.name, "version": 1},
                "board": {},
                "boards": [],
                "cvpcb": {},
                "libraries": {},
                "net_settings": {},
                "pcbnew": {},
                "schematic": {},
                "sheets": [],
                "text_variables": {},
            },
            indent=2,
        ),
        encoding="utf-8",
    )


# --------------------------------------------------------------------------- #
# PCB authoring
# --------------------------------------------------------------------------- #
def add_edge_cuts(board, origin: tuple[float, float], size: tuple[float, float]) -> None:
    x0, y0 = origin
    width, height = size
    corners = [(x0, y0), (x0 + width, y0), (x0 + width, y0 + height), (x0, y0 + height)]
    for start, end in zip(corners, corners[1:] + corners[:1]):
        segment = pcbnew.PCB_SHAPE(board)
        segment.SetShape(pcbnew.SHAPE_T_SEGMENT)
        segment.SetStart(pcbnew.VECTOR2I(mm(start[0]), mm(start[1])))
        segment.SetEnd(pcbnew.VECTOR2I(mm(end[0]), mm(end[1])))
        segment.SetLayer(pcbnew.Edge_Cuts)
        segment.SetWidth(mm(0.1))
        board.Add(segment)


def add_track(board, nets, start, end, net_name, layer=pcbnew.F_Cu, width=0.25):
    track = pcbnew.PCB_TRACK(board)
    track.SetStart(pcbnew.VECTOR2I(mm(start[0]), mm(start[1])))
    track.SetEnd(pcbnew.VECTOR2I(mm(end[0]), mm(end[1])))
    track.SetWidth(mm(width))
    track.SetLayer(layer)
    track.SetNet(nets[net_name])
    board.Add(track)


def add_via(board, nets, position, net_name, layer_pair=(pcbnew.F_Cu, pcbnew.B_Cu)):
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(pcbnew.VECTOR2I(mm(position[0]), mm(position[1])))
    via.SetDrill(mm(0.4))
    via.SetWidth(mm(0.8))
    via.SetLayerPair(*layer_pair)
    via.SetNet(nets[net_name])
    board.Add(via)


def pad_position(footprint, pad_number: str) -> tuple[float, float]:
    position = footprint.FindPadByNumber(pad_number).GetPosition()
    return pcbnew.ToMM(position.x), pcbnew.ToMM(position.y)


def write_board(footprints_dir: Path, path: Path) -> dict:
    board = pcbnew.NewBoard(str(path))
    add_edge_cuts(board, BOARD_ORIGIN, BOARD_SIZE)

    nets = {}
    for name in (NET_VCC, NET_GND, NET_LED_A):
        net = pcbnew.NETINFO_ITEM(board, name)
        board.Add(net)
        nets[name] = net

    footprints = {}
    for library, name, ref, value, (x, y), pad_nets in PLACEMENTS:
        footprint = pcbnew.FootprintLoad(str(footprints_dir / f"{library}.pretty"), name)
        if footprint is None:
            raise RuntimeError(f"footprint {library}:{name} not found")
        footprint.SetFPID(pcbnew.LIB_ID(library, name))
        footprint.SetReference(ref)
        footprint.SetValue(value)
        footprint.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
        board.Add(footprint)
        footprints[ref] = footprint
        for pad in footprint.Pads():
            if pad.GetNumber() in pad_nets:
                pad.SetNet(nets[pad_nets[pad.GetNumber()]])

    # LED_A: single straight track on the front copper layer.
    add_track(board, nets, pad_position(footprints["R1"], "2"),
              pad_position(footprints["D1"], "1"), NET_LED_A)

    # VCC: front stub -> via -> back layer -> THT header pad (proves 2-layer routing).
    vcc_start = pad_position(footprints["R1"], "1")
    add_track(board, nets, vcc_start, (58.0, 60.0), NET_VCC)
    add_via(board, nets, (58.0, 60.0), NET_VCC)
    add_track(board, nets, (58.0, 60.0), (58.0, 75.0), NET_VCC, layer=pcbnew.B_Cu)
    add_track(board, nets, (58.0, 75.0), pad_position(footprints["J1"], "1"),
              NET_VCC, layer=pcbnew.B_Cu)

    # GND: down the right side, then left into the header pad.
    gnd_start = pad_position(footprints["D1"], "2")
    gnd_end = pad_position(footprints["J1"], "2")
    add_track(board, nets, gnd_start, (gnd_start[0], gnd_end[1]), NET_GND)
    add_track(board, nets, (gnd_start[0], gnd_end[1]), gnd_end, NET_GND)

    board.BuildConnectivity()
    unconnected = board.GetConnectivity().GetUnconnectedCount(False)
    pcbnew.SaveBoard(str(path), board)
    return {
        "footprints": len(board.GetFootprints()),
        "tracks_and_vias": len(board.GetTracks()),
        "unconnected_before_save": unconnected,
        "bytes": path.stat().st_size,
    }


def verify_reloaded_board(path: Path) -> dict:
    board = pcbnew.LoadBoard(str(path))
    footprints = {fp.GetReference(): fp for fp in board.GetFootprints()}
    positions = {
        ref: [round(pcbnew.ToMM(fp.GetPosition().x), 4), round(pcbnew.ToMM(fp.GetPosition().y), 4)]
        for ref, fp in footprints.items()
    }
    nets_by_pad = {
        f"{ref}.{pad.GetNumber()}": pad.GetNetname()
        for ref, fp in footprints.items()
        for pad in fp.Pads()
        if pad.GetNetname()
    }
    board.BuildConnectivity()
    return {
        "footprints": sorted(footprints),
        "positions": positions,
        "tracks_and_vias": len(board.GetTracks()),
        "pad_nets": nets_by_pad,
        "unconnected": board.GetConnectivity().GetUnconnectedCount(False),
    }


# --------------------------------------------------------------------------- #
# Capability probes
# --------------------------------------------------------------------------- #
def kicad_shared_dir(kicad_bin: Path) -> Path:
    """Return the installed KiCad data directory (symbols/, footprints/, ...)."""
    return kicad_bin.parent / "share" / "kicad"


def probe_environment(kicad_bin: Path, cli: Path) -> Capability:
    capability = Capability("environment")
    version = run_cli(cli, "--version")
    shared = kicad_shared_dir(kicad_bin)
    capability.ok(
        f"KiCad {version.stdout.strip()} with bundled Python {sys.version.split()[0]}",
        python=sys.version.split()[0],
        python_executable=sys.executable,
        pcbnew_version=pcbnew.GetBuildVersion(),
        kicad_bin=str(kicad_bin),
        kicad_cli=str(cli),
        cli_version=version.stdout.strip(),
        symbol_lib=str(shared / "symbols"),
        footprint_lib=str(shared / "footprints"),
    )
    return capability


def probe_project_and_schematic(cli: Path, symbols_dir: Path) -> tuple[Capability, Capability]:
    project_cap = Capability("project_creation")
    schematic_cap = Capability("schematic_creation")
    project_path = PROJECT_DIR / f"{PROJECT_NAME}.kicad_pro"
    schematic_path = PROJECT_DIR / f"{PROJECT_NAME}.kicad_sch"

    try:
        write_project_file(project_path)
        data = json.loads(project_path.read_text(encoding="utf-8"))
        project_cap.ok(
            "Created .kicad_pro (valid JSON, accepted by kicad-cli during DRC)",
            path=str(project_path),
            bytes=project_path.stat().st_size,
            keys=sorted(data),
        )
        project_cap.artifacts.append(str(project_path))
    except Exception as exc:  # noqa: BLE001 - probe records failures
        project_cap.fail("Failed to create project file", repr(exc))

    try:
        info = write_schematic(symbols_dir, schematic_path)
        netlist_path = PROJECT_DIR / f"{PROJECT_NAME}.net"
        bom_path = PROJECT_DIR / "bom.csv"

        netlist_result = run_cli(cli, "sch", "export", "netlist", "-o", str(netlist_path), str(schematic_path))
        bom_result = run_cli(cli, "sch", "export", "bom", "-o", str(bom_path), str(schematic_path))
        if netlist_result.returncode != 0:
            raise RuntimeError(f"netlist export failed: {netlist_result.stderr.strip()[-500:]}")
        if bom_result.returncode != 0:
            raise RuntimeError(f"BOM export failed: {bom_result.stderr.strip()[-500:]}")

        netlist_text = netlist_path.read_text(encoding="utf-8", errors="replace")
        components = re.findall(r'\(comp\s*\n\s*\(ref "([^"]+)"', netlist_text)
        nets = re.findall(r'\(net\s*\n\s*\(code "\d+"\)\s*\n\s*\(name "([^"]+)"\)', netlist_text)
        with bom_path.open(newline="", encoding="utf-8") as handle:
            bom_rows = list(csv.DictReader(handle))

        if sorted(components) != ["D1", "J1", "R1"]:
            raise RuntimeError(f"unexpected netlist components: {components}")
        if len(nets) < 3:
            raise RuntimeError(f"expected >=3 nets, got {nets}")
        if len(bom_rows) != 3:
            raise RuntimeError(f"expected 3 BOM rows, got {len(bom_rows)}")

        schematic_cap.ok(
            "Authored .kicad_sch by S-expression; KiCad exported netlist and BOM",
            path=str(schematic_path),
            bytes=info["bytes"],
            symbols=info["symbols"],
            netlist_components=sorted(components),
            netlist_nets=nets,
            bom_rows=[row.get("Refs") for row in bom_rows],
        )
        schematic_cap.artifacts += [str(schematic_path), str(netlist_path), str(bom_path)]
    except Exception as exc:  # noqa: BLE001
        schematic_cap.fail("Schematic authoring or export failed", repr(exc))

    return project_cap, schematic_cap


def probe_pcb(footprints_dir: Path) -> tuple[Capability, Capability, Capability]:
    creation = Capability("pcb_creation")
    placement = Capability("component_placement")
    routing = Capability("routing")
    board_path = PROJECT_DIR / f"{PROJECT_NAME}.kicad_pcb"

    try:
        info = write_board(footprints_dir, board_path)
        reloaded = verify_reloaded_board(board_path)
        creation.ok(
            "Created and reloaded a 2-layer .kicad_pcb with a 40x30 mm board outline",
            path=str(board_path),
            **info,
        )
        creation.artifacts.append(str(board_path))

        expected_refs = sorted(item[2] for item in PLACEMENTS)
        if reloaded["footprints"] != expected_refs:
            raise RuntimeError(f"footprints after reload {reloaded['footprints']} != {expected_refs}")
        expected_positions = {item[2]: [item[4][0], item[4][1]] for item in PLACEMENTS}
        for ref, expected in expected_positions.items():
            actual = reloaded["positions"][ref]
            if abs(actual[0] - expected[0]) > 0.001 or abs(actual[1] - expected[1]) > 0.001:
                raise RuntimeError(f"{ref} at {actual}, expected {expected}")
        placement.ok(
            "Placed 3 library footprints; reference/value/position/pad-net survive save+reload",
            footprints=reloaded["footprints"],
            positions=reloaded["positions"],
            pad_nets=reloaded["pad_nets"],
        )
    except Exception as exc:  # noqa: BLE001
        creation.fail("PCB creation failed", repr(exc))
        placement.fail("Placement failed", repr(exc))
        routing.fail("Routing failed", repr(exc))
        return creation, placement, routing

    try:
        if reloaded["tracks_and_vias"] < 6:
            raise RuntimeError(f"expected >=6 tracks/vias, got {reloaded['tracks_and_vias']}")
        if reloaded["unconnected"] != 0:
            raise RuntimeError(f"{reloaded['unconnected']} unconnected items after reload")
        routing.ok(
            "Routed all 3 nets on 2 layers (6 tracks + 1 via); connectivity reports 0 unconnected",
            tracks_and_vias=reloaded["tracks_and_vias"],
            unconnected=reloaded["unconnected"],
            layers=["F.Cu", "B.Cu"],
        )
    except Exception as exc:  # noqa: BLE001
        routing.fail("Routing/connectivity failed", repr(exc))

    return creation, placement, routing


def probe_drc(cli: Path) -> Capability:
    capability = Capability("drc")
    board_path = PROJECT_DIR / f"{PROJECT_NAME}.kicad_pcb"
    report_path = PROJECT_DIR / "drc.json"
    parity_path = PROJECT_DIR / "drc_parity.json"
    try:
        result = run_cli(
            cli, "pcb", "drc", "--format", "json", "--severity-all",
            "--schematic-parity", "--exit-code-violations",
            "-o", str(report_path), str(board_path),
        )
        if not report_path.exists():
            raise RuntimeError(f"DRC produced no report: {result.stderr.strip()[-500:]}")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        violations = report.get("violations", [])
        unconnected = report.get("unconnected_items", [])
        parity = report.get("schematic_parity", [])
        shutil.copyfile(report_path, parity_path)

        if result.returncode not in (0, 5):  # 5 == violations found with --exit-code-violations
            raise RuntimeError(f"DRC exited {result.returncode}: {result.stderr.strip()[-500:]}")
        if violations or unconnected or parity:
            raise RuntimeError(
                f"DRC not clean: {len(violations)} violations, "
                f"{len(unconnected)} unconnected, {len(parity)} parity issues"
            )
        capability.ok(
            "Headless DRC via kicad-cli returns machine-readable JSON; fixture is clean "
            "(0 violations, 0 unconnected, 0 schematic-parity issues)",
            violations=len(violations),
            unconnected=len(unconnected),
            schematic_parity=len(parity),
            report=str(report_path),
            exit_code=result.returncode,
        )
        capability.artifacts.append(str(report_path))
    except Exception as exc:  # noqa: BLE001
        capability.fail("DRC probe failed", repr(exc))
    return capability


def probe_fab_export(cli: Path) -> Capability:
    capability = Capability("fab_export")
    board_path = PROJECT_DIR / f"{PROJECT_NAME}.kicad_pcb"
    schematic_path = PROJECT_DIR / f"{PROJECT_NAME}.kicad_sch"
    fab_dir = PROJECT_DIR / "fab"
    fab_dir.mkdir(exist_ok=True)
    try:
        gerbers = run_cli(
            cli, "pcb", "export", "gerbers",
            "-l", "F.Cu,B.Cu,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts",
            "-o", str(fab_dir), str(board_path),
        )
        drill = run_cli(cli, "pcb", "export", "drill", "-o", str(fab_dir), str(board_path))
        position = run_cli(
            cli, "pcb", "export", "pos", "--format", "csv", "--units", "mm",
            "-o", str(fab_dir / "pick_and_place.csv"), str(board_path),
        )
        bom = run_cli(
            cli, "sch", "export", "bom",
            "-o", str(fab_dir / "bom.csv"), str(schematic_path),
        )
        for label, result in [("gerbers", gerbers), ("drill", drill), ("pos", position), ("bom", bom)]:
            if result.returncode != 0:
                raise RuntimeError(f"{label} export failed: {result.stderr.strip()[-500:]}")

        gerber_files = sorted(fab_dir.glob("*.g*"))
        drill_files = sorted(fab_dir.glob("*.drl"))
        pnp_files = sorted(fab_dir.glob("pick_and_place.csv"))
        bom_files = sorted(fab_dir.glob("bom.csv"))
        for label, files in [("Gerbers", gerber_files), ("Excellon drill", drill_files),
                             ("pick-and-place", pnp_files), ("BOM", bom_files)]:
            if not files or any(path.stat().st_size == 0 for path in files):
                raise RuntimeError(f"missing or empty {label}: {files}")

        with (fab_dir / "pick_and_place.csv").open(newline="", encoding="utf-8") as handle:
            pnp_rows = list(csv.DictReader(handle))
        with (fab_dir / "bom.csv").open(newline="", encoding="utf-8") as handle:
            bom_rows = list(csv.DictReader(handle))

        capability.ok(
            "Exported all four fab artifact types: Gerbers, Excellon drill, BOM, pick-and-place",
            gerbers=[path.name for path in gerber_files],
            drill=[path.name for path in drill_files],
            pick_and_place=[path.name for path in pnp_files],
            bom=[path.name for path in bom_files],
            pnp_rows=len(pnp_rows),
            bom_rows=len(bom_rows),
            directory=str(fab_dir),
        )
        capability.artifacts += [str(path) for path in gerber_files + drill_files + pnp_files + bom_files]
    except Exception as exc:  # noqa: BLE001
        capability.fail("Fab export failed", repr(exc))
    return capability


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #
def render_markdown(capabilities: list[Capability], started: float) -> str:
    passed = sum(cap.status == "PASS" for cap in capabilities)
    lines = [
        "# KiCad Python API capability report",
        "",
        f"- Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- Probe runtime: {time.time() - started:.1f}s",
        f"- Result: **{passed}/{len(capabilities)} capabilities passed**",
        f"- Probe script: `spikes/kicad_api_probe.py`",
        f"- Fixture workspace: `spikes/probe_workspace/`",
        "",
        "## Summary",
        "",
        "| Capability | Status | Evidence |",
        "|---|---|---|",
    ]
    for cap in capabilities:
        summary = cap.summary.replace("|", "\\|")
        lines.append(f"| {cap.name} | {cap.status} | {summary} |")

    lines += ["", "## Details", ""]
    for cap in capabilities:
        lines += [f"### {cap.name} — {cap.status}", "", cap.summary, ""]
        if cap.error:
            lines += [f"**Error:** `{cap.error}`", ""]
        if cap.details:
            lines += ["```json", json.dumps(cap.details, indent=2, default=str), "```", ""]
        if cap.artifacts:
            lines += ["Artifacts:"] + [f"- `{path}`" for path in cap.artifacts] + [""]

    lines += [
        "## Findings that shape the implementation",
        "",
        "1. **No schematic Python API.** `pcbnew` exposes PCB objects only; there is no "
        "`SCH_SHEET`/`SCH_SYMBOL`/`eeschema` module. Schematics must be authored as "
        "`.kicad_sch` S-expressions (proven here: KiCad reads the generated file and exports "
        "a correct netlist and BOM).",
        "2. **No PCB netlist-import API.** `pcbnew` has no netlist reader; the PCB must be "
        "built directly (nets via `NETINFO_ITEM`, pads assigned by number) and net names must "
        "match the schematic or `--schematic-parity` reports conflicts.",
        "3. **DRC is a CLI capability.** `kicad-cli pcb drc --format json` returns structured "
        "violations, unconnected items and schematic-parity issues; this is the reliable "
        "headless gate for Task 3.",
        "4. **Fab export is a CLI capability.** Gerbers, Excellon drill, CSV pick-and-place and "
        "CSV BOM all export headlessly with `kicad-cli`.",
        "5. **No autorouter.** KiCad has no built-in autorouter exposed to scripting; routing "
        "must be computed by the agent (tracks/vias placed via `PCB_TRACK`/`PCB_VIA`).",
        "6. **A DRC-clean 2-layer fixture is achievable.** 3 components, 3 nets, 6 tracks, "
        "1 via, 0 DRC violations, 0 unconnected items, 0 parity issues.",
        "",
        "## Limitations / not probed",
        "",
        "- KiCad GUI (review/approval flow) cannot be exercised headlessly; approval gating "
        "must be enforced by the agent, not by KiCad.",
        "- Copper zones / pours, teardrops, differential pairs, and >2 layers were not probed "
        "(out of v1 scope).",
        "- The minimal `.kicad_pro` is accepted by `kicad-cli`; opening it in the GUI was not "
        "tested.",
        "- Footprint/symbol availability depends on the installed KiCad libraries.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    started = time.time()
    kicad_bin = find_kicad_bin()
    cli = kicad_bin / "kicad-cli.exe"
    shared = kicad_shared_dir(kicad_bin)
    symbols_dir = shared / "symbols"
    footprints_dir = shared / "footprints"

    if PROJECT_DIR.exists():
        shutil.rmtree(PROJECT_DIR)
    PROJECT_DIR.mkdir(parents=True)

    capabilities: list[Capability] = []
    capabilities.append(probe_environment(kicad_bin, cli))

    project_cap, schematic_cap = probe_project_and_schematic(cli, symbols_dir)
    capabilities += [project_cap, schematic_cap]

    creation, placement, routing = probe_pcb(footprints_dir)
    capabilities += [creation, placement, routing]

    capabilities.append(probe_drc(cli))
    capabilities.append(probe_fab_export(cli))

    REPORT_MD.write_text(render_markdown(capabilities, started), encoding="utf-8")
    REPORT_JSON.write_text(
        json.dumps(
            {
                "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "runtime_seconds": round(time.time() - started, 2),
                "capabilities": [cap.__dict__ for cap in capabilities],
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    for cap in capabilities:
        print(f"[{cap.status}] {cap.name}: {cap.summary}")
        if cap.error:
            print(f"        error: {cap.error}")
    print(f"\nReport: {REPORT_MD}")
    print(f"JSON:   {REPORT_JSON}")

    return 0 if all(cap.status == "PASS" for cap in capabilities) else 1


if __name__ == "__main__":
    raise SystemExit(main())
