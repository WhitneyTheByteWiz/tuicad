"""Build a board end-to-end and file it in the PCB STORAGE ROOM.

One call takes a board intent (and its planner) through the whole pipeline and
writes an organized, self-describing build directory: the design spec, the
KiCad project, the fab package, the 3D models, and a report. The layout lets
a person (or a later session) review, order, and re-open a build without
guessing which file is which::

    PCB STORAGE ROOM/<board-name>-<timestamp>/
        spec.md                     the design spec the build ran from
        design/<name>.kicad_pcb     the routed board
        design/<name>.kicad_sch     the schematic
        design/<name>.kicad_pro     the KiCad project file
        fab/                        Gerbers, Excellon drill, BOM, pick-and-place
        3d/<name>.glb               the 3D model (KiCad 3D viewer / raytracing)
        3d/<name>.step              the MCAD exchange model
        report.md                   DRC counts, artifacts, how to order

KiCad is the single source of every artifact: the board and schematic are
KiCad formats, the fab package and 3D models come from kicad-cli, and both
open in the KiCad editors.
"""

from __future__ import annotations

import datetime as _datetime
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ai_kicad.agent.loop import DesignPlanner, run_design_loop
from ai_kicad.agent.repair import design_with_repair
from ai_kicad.design.apply import KicadProject
from ai_kicad.design.drc import DRCReport, canExport, find_kicad_cli, run_drc
from ai_kicad.design.ops import UserIntent
from ai_kicad.fab.approval import issue_approval
from ai_kicad.fab.export import FabArtifacts, export_fab
from ai_kicad.fab.token import ApprovalToken

DEFAULT_STORAGE = "PCB STORAGE ROOM"


@dataclass(frozen=True)
class BuildRecord:
    """Where one build landed and what it produced."""

    name: str
    directory: Path
    spec: Path
    board: Path
    schematic: Path
    fab: FabArtifacts
    glb: Path
    step: Path
    report: Path
    drc: DRCReport


class SchematicWriter(Protocol):
    """Authors a .kicad_sch for the design (no schematic Python API exists)."""

    def __call__(self, path: Path, project_name: str) -> None: ...


def _slug(text: str) -> str:
    """Filesystem-safe board name from an intent's first words."""
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    return "-".join(words[:4]) or "board"


def _write_spec(path: Path, intent: str, name: str) -> None:
    path.write_text(
        "# Design spec\n\n"
        f"**Board:** {name}\n\n"
        f"**Intent (verbatim):** {intent}\n\n"
        "The planner that produced this build owns every circuit decision;\n"
        "this file records the brief the build ran from.\n",
        encoding="utf-8",
    )


def _write_report(
    path: Path,
    *,
    name: str,
    intent: str,
    drc: DRCReport,
    fab: FabArtifacts,
    glb: Path,
    step: Path,
) -> None:
    lines = [
        f"# Build report: {name}",
        "",
        f"- Intent: {intent}",
        "- Built: " + _datetime.datetime.now().isoformat(timespec="seconds"),
        f"- DRC: {len(drc.violations)} violations, "
        f"{len(drc.unconnected_items)} unconnected, "
        f"{len(drc.schematic_parity)} parity issues",
        f"- Export gate: {'clean' if canExport(drc) else 'BLOCKED'}",
        "",
        "## Fab package (send this folder to JLCPCB/Pcbway)",
        "",
    ]
    lines += [f"- {p.name}" for p in sorted(fab.all_files)]
    lines += [
        "",
        "## 3D models",
        "",
        f"- {glb.name} (opens in the KiCad 3D viewer; raytraced render)",
        f"- {step.name} (MCAD exchange)",
        "",
        "## Re-opening",
        "",
        f"- Board: open {path.parent.name}/design/{name}.kicad_pcb in pcbnew",
        f"- Schematic: open design/{name}.kicad_sch in eeschema",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _export_3d(board: Path, model_dir: Path, name: str) -> tuple[Path, Path]:
    """Export the board's 3D models through kicad-cli (GLB + STEP)."""
    cli = str(find_kicad_cli())
    glb = model_dir / f"{name}.glb"
    step = model_dir / f"{name}.step"
    for subcommand, out in (("glb", glb), ("step", step)):
        result = subprocess.run(
            [cli, "pcb", "export", subcommand, "-o", str(out), str(board)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        if result.returncode != 0 or not out.is_file():
            raise RuntimeError(
                f"kicad-cli pcb export {subcommand} failed: "
                f"{result.stderr.strip()[-300:]}"
            )
    return glb, step


def build_board(
    intent_text: str,
    planner: DesignPlanner,
    write_schematic: SchematicWriter,
    *,
    name: str | None = None,
    storage_root: str | Path | None = None,
    stamp: str | None = None,
    approval: ApprovalToken | None = None,
    auto_approve: bool = False,
    use_repair_loop: bool = False,
) -> BuildRecord:
    """Run the full pipeline for intent_text and file the build.

    planner makes every circuit decision (a deterministic planner today; an
    LLM planner when one is wired in). write_schematic authors the
    schematic, because KiCad exposes no schematic Python API.

    The fab export is approval-gated (G5): pass a token minted by the
    user-facing layer, or set auto_approve when the operator is present and
    the approval secret is provisioned. Without either, nothing ships and
    the error names the exact approval command to run.

    use_repair_loop drives the plan-apply-DRC-repair cycle instead of a
    single plan pass - the mode an LLM planner needs.
    """
    intent = UserIntent(intent_text)
    name = name or _slug(intent_text)
    stamp = stamp or _datetime.datetime.now().strftime("%Y%m%d-%H%M%S")

    root = Path(storage_root) if storage_root is not None else Path(DEFAULT_STORAGE)
    build_dir = root / f"{name}-{stamp}"
    design_dir = build_dir / "design"
    fab_dir = build_dir / "fab"
    model_dir = build_dir / "3d"
    for directory in (design_dir, fab_dir, model_dir):
        directory.mkdir(parents=True, exist_ok=True)

    spec_path = build_dir / "spec.md"
    _write_spec(spec_path, intent_text, name)

    # 1. The agent decides the design and applies it to a real KiCad project.
    board = design_dir / f"{name}.kicad_pcb"
    schematic = design_dir / f"{name}.kicad_sch"
    project = KicadProject(board)
    if use_repair_loop:
        design_with_repair(intent, project, planner)
    else:
        run_design_loop(intent, project, planner)
    project.save()
    write_schematic(schematic, name)

    # 2. DRC is the gate; the build stops before anything ships if it fails.
    drc = run_drc(project)
    if not canExport(drc):
        raise RuntimeError(
            f"DRC blocked the build: {len(drc.violations)} violations, "
            f"{len(drc.unconnected_items)} unconnected, "
            f"{len(drc.schematic_parity)} parity issues"
        )

    # 3. Approval (G5): the user-facing token, or auto_approve for runs the
    #    operator is driving themselves.
    if approval is None:
        if not auto_approve:
            raise PermissionError(
                "no approval for this design; run "
                f"python -m ai_kicad.fab.approval {board} "
                "--schematic {schematic} and pass the token, "
                "or call with auto_approve=True"
            )
        approval = issue_approval(project, schematic=schematic)

    # 4. Fab package through the approval-gated export.
    fab = export_fab(project, approval, output_dir=fab_dir)

    # 5. 3D models for the KiCad 3D viewer (raytraced render) and MCAD.
    glb, step = _export_3d(board, model_dir, name)

    report_path = build_dir / "report.md"
    _write_report(
        report_path,
        name=name,
        intent=intent_text,
        drc=drc,
        fab=fab,
        glb=glb,
        step=step,
    )
    return BuildRecord(
        name=name,
        directory=build_dir,
        spec=spec_path,
        board=board,
        schematic=schematic,
        fab=fab,
        glb=glb,
        step=step,
        report=report_path,
        drc=drc,
    )


__all__ = ["BuildRecord", "build_board"]


# --------------------------------------------------------------------------- #
# CLI: python -m ai_kicad.build "<intent>" [--name N] [--storage DIR]
# --------------------------------------------------------------------------- #
def _flasher_class() -> tuple[object, object]:
    """The 555-flasher board class: its deterministic planner + schematic
    writer, currently housed in the acceptance harness and graduating to a
    production board module as more classes are added."""
    import importlib.util
    import sys

    harness_path = (
        Path(__file__).resolve().parents[2]
        / "tests"
        / "ai_kicad"
        / "acceptance"
        / "test_end_to_end.py"
    )
    spec = importlib.util.spec_from_file_location("ai_kicad_flasher", harness_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["ai_kicad_flasher"] = module
    spec.loader.exec_module(module)
    return module.Stub555Planner(), module.write_schematic


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m ai_kicad.build",
        description=(
            "Design a board from a board intent and file the build "
            "(schematic, PCB, fab package, 3D) in the PCB STORAGE ROOM."
        ),
    )
    parser.add_argument("intent", help="what to build, in everyday description")
    parser.add_argument("--name", help="build name (default: from the intent)")
    parser.add_argument(
        "--storage",
        default=DEFAULT_STORAGE,
        help=f"storage root (default: ./{DEFAULT_STORAGE})",
    )
    parser.add_argument(
        "--planner",
        choices=("deterministic", "llm"),
        default="deterministic",
        help=(
            "deterministic: the flasher board class (the only shipped "
            "class); llm: the LLM planner with the DRC repair loop (needs "
            "NVIDIA_API_KEY)"
        ),
    )
    parser.add_argument(
        "--auto-approve",
        action="store_true",
        help=(
            "issue the approval token in-process; only for runs the operator "
            "is driving themselves, with the approval secret provisioned"
        ),
    )
    args = parser.parse_args(argv)

    use_repair = args.planner == "llm"
    try:
        # The schematic writer ships per board class (KiCad has no schematic
        # API); the planner can be the class planner or the LLM. If the LLM
        # plans a different board than the class, schematic-parity DRC
        # blocks the build rather than shipping a mismatched schematic.
        class_planner, write_schematic = _flasher_class()
        if use_repair:
            from ai_kicad.agent.llm import nvidia_planner

            planner = nvidia_planner()
        else:
            planner = class_planner
    except (FileNotFoundError, ImportError) as exc:  # pragma: no cover
        print(f"planner unavailable: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 5

    try:
        record = build_board(
            args.intent,
            planner,
            write_schematic,
            name=args.name,
            storage_root=args.storage,
            auto_approve=args.auto_approve,
            use_repair_loop=use_repair,
        )
    except PermissionError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 4

    print(f"build filed: {record.directory}")
    print(f"  spec:        {record.spec}")
    print(f"  board:       {record.board}")
    print(f"  schematic:   {record.schematic}")
    print(f"  fab:         {record.fab.directory} (complete={record.fab.complete})")
    print(f"  3d:          {record.glb.name}, {record.step.name}")
    print(f"  report:      {record.report}")
    print("DRC: "
          f"{len(record.drc.violations)} violations, "
          f"{len(record.drc.unconnected_items)} unconnected, "
          f"{len(record.drc.schematic_parity)} parity issues")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
