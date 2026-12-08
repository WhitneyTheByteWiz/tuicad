"""Fab export gated on a user-issued approval and a clean DRC report.

KiCad exposes fab outputs through ``kicad-cli``, not ``pcbnew`` (see the Task 1
capability report). :func:`export_fab` is the only path that runs those CLI
exports: it first verifies the signed :class:`ApprovalToken` issued by the
user-facing :mod:`ai_kicad.fab.approval` layer against the saved design, then
consumes Task 3's :func:`~ai_kicad.design.drc.canExport` gate, and only then
produces Gerbers, Excellon drill, BOM and pick-and-place files.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from ai_kicad.design.drc import (
    DRCReport,
    ProjectWithBoardPath,
    canExport,
    find_kicad_cli,
    run_drc,
)
from ai_kicad.fab.token import (
    ApprovalRequiredError,
    ApprovalToken,
    load_secret,
    resolve_project_paths,
    verify_approval,
)

_GERBER_LAYERS = "F.Cu,B.Cu,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts"
_DEFAULT_TIMEOUT = 180  # seconds, same budget as DRC
_ARTIFACT_NAMES = ("bom.csv", "pick_and_place.csv")
_ARTIFACT_PATTERNS = ("*.g*", "*.drl")
# A Gerber *set* must include these layers (matched after the "<board>-"
# prefix); anything less is a partial plot, not a fab package.
_REQUIRED_GERBERS = ("F_Cu.gtl", "B_Cu.gbl", "Edge_Cuts.gm1")


class DRCBlockedError(RuntimeError):
    """Raised when a design with DRC findings is submitted for fab export."""


@dataclass(frozen=True)
class FabArtifacts:
    """The four artifact families produced by one fab export."""

    gerbers: tuple[Path, ...]
    drill: tuple[Path, ...]
    bom: Path
    pick_and_place: Path
    directory: Path

    @property
    def all_files(self) -> tuple[Path, ...]:
        return (*self.gerbers, *self.drill, self.bom, self.pick_and_place)

    @property
    def complete(self) -> bool:
        """True only if every artifact family exists and looks like itself.

        Existence plus non-emptiness is not enough: the Gerber set must carry
        the copper and outline layers a fab needs, and the drill file must be
        an Excellon program (``M48`` header), not any file named ``*.drl``.
        """
        if not (
            self.gerbers
            and self.drill
            and self.bom.is_file()
            and self.pick_and_place.is_file()
        ):
            return False
        if not all(path.stat().st_size > 0 for path in self.all_files):
            return False
        # Match on the file-name suffix: board names may themselves contain
        # hyphens (launcher-ok-F_Cu.gtl), so splitting on the first hyphen
        # would misread the layer.
        if not all(
            any(path.name.endswith("-" + layer) for path in self.gerbers)
            for layer in _REQUIRED_GERBERS
        ):
            return False
        return all(_is_excellon(path) for path in self.drill)


def _is_excellon(path: Path) -> bool:
    """True when the file starts with the Excellon drill magic (``M48``)."""
    try:
        with path.open("rb") as handle:
            return handle.read(3) == b"M48"
    except OSError:
        return False


def _save(project: object) -> None:
    save = getattr(project, "save", None)
    if callable(save):
        save()


def _cli_argv(cli: str | Path | Sequence[str] | None) -> list[str]:
    if cli is None:
        return [str(find_kicad_cli())]
    if isinstance(cli, (str, Path)):
        return [str(cli)]
    return list(cli)


def _run_cli(argv: Sequence[str], label: str, timeout: int) -> None:
    result = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if result.returncode != 0:
        detail = result.stderr.strip()[-500:]
        raise RuntimeError(f"{label} failed (exit {result.returncode}): {detail}")


def _clean_artifacts(fab_dir: Path) -> None:
    """Remove this export's expected outputs before running the CLI.

    Completeness is checked by discovering files in ``fab_dir``; without this
    step, a CLI that exits 0 without writing (and stale files from an earlier
    run) would be reported as a successful export.
    """
    for pattern in _ARTIFACT_PATTERNS:
        for path in fab_dir.glob(pattern):
            if path.is_file():
                path.unlink()
    for name in _ARTIFACT_NAMES:
        path = fab_dir / name
        if path.is_file():
            path.unlink()


def export_fab(
    project: str | Path | ProjectWithBoardPath,
    approval: ApprovalToken | None,
    *,
    cli: str | Path | Sequence[str] | None = None,
    schematic: str | Path | None = None,
    output_dir: str | Path | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> FabArtifacts:
    """Export fab artifacts for ``project`` after both required gates pass.

    ``approval`` must be a signed token issued for this exact design by the
    user-facing approval layer (G5); the schematic override, when given, must
    be the one the user approved. DRC always runs here through ``cli`` (G3):
    there is deliberately no way to supply a report, because an unbound
    report would let a DRC-dirty board through the gate. Neither CLI export
    nor the output directory is touched when a gate fails. ``cli`` accepts a
    kicad-cli path or an argv prefix for testing.
    """
    _save(project)
    board, schematic_path = resolve_project_paths(project, schematic)
    verify_approval(approval, board=board, schematic=schematic_path, secret=load_secret())

    drc = run_drc(project, cli=cli, timeout=timeout)
    if not canExport(drc):
        raise DRCBlockedError("design has DRC findings; fab export is blocked")

    if not schematic_path.is_file():
        raise FileNotFoundError(f"schematic file {schematic_path} does not exist")

    fab_dir = Path(output_dir) if output_dir is not None else board.parent / "fab"
    fab_dir.mkdir(parents=True, exist_ok=True)
    _clean_artifacts(fab_dir)
    argv = _cli_argv(cli)

    _run_cli(
        [
            *argv,
            "pcb",
            "export",
            "gerbers",
            "-l",
            _GERBER_LAYERS,
            "-o",
            str(fab_dir),
            str(board),
        ],
        "kicad-cli pcb export gerbers",
        timeout,
    )
    _run_cli(
        [*argv, "pcb", "export", "drill", "-o", str(fab_dir), str(board)],
        "kicad-cli pcb export drill",
        timeout,
    )

    pick_and_place = fab_dir / "pick_and_place.csv"
    _run_cli(
        [
            *argv,
            "pcb",
            "export",
            "pos",
            "--format",
            "csv",
            "--units",
            "mm",
            "-o",
            str(pick_and_place),
            str(board),
        ],
        "kicad-cli pcb export pos",
        timeout,
    )

    bom = fab_dir / "bom.csv"
    _run_cli(
        [*argv, "sch", "export", "bom", "-o", str(bom), str(schematic_path)],
        "kicad-cli sch export bom",
        timeout,
    )

    # The .gbrjob job file is bookkeeping, not a Gerber: it must never count
    # toward the plotted set.
    gerbers = tuple(
        sorted(p for p in fab_dir.glob("*.g*") if p.suffix != ".gbrjob")
    )
    artifacts = FabArtifacts(
        gerbers=gerbers,
        drill=tuple(sorted(fab_dir.glob("*.drl"))),
        bom=bom,
        pick_and_place=pick_and_place,
        directory=fab_dir,
    )
    if not artifacts.complete:
        raise RuntimeError(f"incomplete fab artifacts in {fab_dir}")
    return artifacts


__all__ = [
    "ApprovalRequiredError",
    "ApprovalToken",
    "DRCBlockedError",
    "FabArtifacts",
    "export_fab",
]
