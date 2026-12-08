"""DRC gate: run headless DRC and veto export while the design is dirty.

KiCad exposes DRC through ``kicad-cli pcb drc --format json``, not through
``pcbnew`` (see the Task 1 capability report). :func:`run_drc` checks the
design on disk, :class:`DRCReport` holds the machine-readable findings, and
:func:`canExport` is the single veto used by the fab-export task: any DRC
violation, unconnected item, or schematic-parity issue blocks export.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

_CLI_NAMES = ("kicad-cli.exe", "kicad-cli")
_REPORT_SECTIONS = ("violations", "unconnected_items", "schematic_parity")
_DEFAULT_TIMEOUT = 180  # seconds, same budget as the Task 1 probe


@dataclass(frozen=True)
class DRCReport:
    """Findings from one kicad-cli DRC run.

    Entries are the raw JSON objects emitted by KiCad, so no diagnostic
    information is lost. All three sections are gating: a board with
    unconnected pads or schematic mismatches is no more manufacturable than
    one with an explicit DRC violation.
    """

    violations: tuple[Mapping[str, Any], ...] = ()
    unconnected_items: tuple[Mapping[str, Any], ...] = ()
    schematic_parity: tuple[Mapping[str, Any], ...] = ()
    source: str | None = None

    @property
    def clean(self) -> bool:
        """True when KiCad found nothing that should block export."""
        return not (self.violations or self.unconnected_items or self.schematic_parity)


def parse_drc_report(text: str) -> DRCReport:
    """Parse the JSON printed by ``kicad-cli pcb drc --format json``.

    The ``violations`` section is required; the other two are optional for
    older KiCad reports. A present section that is not a list is rejected, so
    a broken report can never be mistaken for a clean design.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid DRC JSON report: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("DRC report must be a JSON object")
    if "violations" not in data:
        raise ValueError("DRC report is missing the 'violations' section")

    sections: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for name in _REPORT_SECTIONS:
        value = data.get(name, [])
        if not isinstance(value, list):
            raise ValueError(f"DRC report field {name!r} must be a list")
        sections[name] = tuple(value)

    source = data.get("source")
    return DRCReport(
        violations=sections["violations"],
        unconnected_items=sections["unconnected_items"],
        schematic_parity=sections["schematic_parity"],
        source=source if isinstance(source, str) else None,
    )


def canExport(drc: DRCReport) -> bool:
    """Return True only when ``drc`` is clean enough to allow fab export."""
    return drc.clean


# Idiomatic spelling for Python callers; the plan names the gate ``canExport``.
can_export = canExport


class ProjectWithBoardPath(Protocol):
    """A project handle that knows where its board file lives.

    ``save()`` is used when present (as on :class:`KicadProject`) so DRC sees
    in-memory edits, but a bare path or read-only handle is also accepted.
    """

    path: str | Path


def _version_key(path: Path) -> tuple[int, ...]:
    # <root>/<version>/bin/kicad-cli(.exe) -> prefer the newest installed version
    parts = re.findall(r"\d+", path.parents[1].name)
    return tuple(int(part) for part in parts) or (0,)


def find_kicad_cli() -> Path:
    """Locate ``kicad-cli``; ``KICAD_BIN`` overrides discovery.

    Discovery order: ``KICAD_BIN`` override, then ``PATH``, then the usual
    per-OS install locations (newest version wins where KiCad is versioned).
    """
    override = os.environ.get("KICAD_BIN")
    if override:
        base = Path(override)
        for name in _CLI_NAMES:
            candidate = base / name
            if candidate.is_file():
                return candidate
        raise FileNotFoundError(
            f"KICAD_BIN={override!r} does not contain kicad-cli"
        )

    on_path = shutil.which("kicad-cli")
    if on_path:
        return Path(on_path)

    candidates: list[Path] = []
    # Windows: <root>/<version>/bin/kicad-cli.exe
    for root in (
        Path(r"C:\Program Files\KiCad"),
        Path(r"C:\Program Files (x86)\KiCad"),
    ):
        if not root.is_dir():
            continue
        for bin_dir in root.glob("*/bin"):
            for name in _CLI_NAMES:
                candidate = bin_dir / name
                if candidate.is_file():
                    candidates.append(candidate)
    # macOS: the KiCad app bundle
    mac_cli = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
    if mac_cli.is_file():
        candidates.append(mac_cli)
    # Linux: distro packages on PATH are covered by which(); these are the
    # common non-PATH locations (flatpak, /usr/local)
    for candidate in (
        Path("/usr/local/bin/kicad-cli"),
        Path("/usr/bin/kicad-cli"),
    ):
        if candidate.is_file():
            candidates.append(candidate)

    if not candidates:
        raise FileNotFoundError(
            "kicad-cli not found; install KiCad, or set KICAD_BIN to the "
            "directory containing kicad-cli"
        )
    return sorted(candidates, key=_version_key)[-1]


def _board_path(project: str | Path | ProjectWithBoardPath) -> Path:
    path = Path(project) if isinstance(project, (str, Path)) else Path(project.path)
    if path.suffix in ("", ".kicad_pro"):
        path = path.with_suffix(".kicad_pcb")
    if not path.is_file():
        raise FileNotFoundError(
            f"board file {path} does not exist; save the KiCad project before DRC"
        )
    return path


def run_drc(
    project: str | Path | ProjectWithBoardPath,
    *,
    cli: str | Path | Sequence[str] | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> DRCReport:
    """Run ``kicad-cli pcb drc`` on ``project`` and return its findings.

    A project handle with ``save()`` is saved first so DRC checks the current
    in-memory design, not a stale board on disk. A path is checked as-is.

    ``cli`` may be a path to kicad-cli or an argv prefix (e.g.
    ``[sys.executable, fake_cli]``) for testing; otherwise the installed CLI is
    discovered. Exit code 5 means "violations found with
    ``--exit-code-violations``" and is handled through the JSON report; any
    other non-zero exit is an error.
    """
    save = getattr(project, "save", None)
    if callable(save):
        save()
    board = _board_path(project)

    if cli is None:
        argv = [str(find_kicad_cli())]
    elif isinstance(cli, (str, Path)):
        argv = [str(cli)]
    else:
        argv = list(cli)

    with tempfile.TemporaryDirectory(prefix="tuicad-drc-") as tmp:
        report_path = Path(tmp) / "drc.json"
        command = [
            *argv,
            "pcb",
            "drc",
            "--format",
            "json",
            "--severity-all",
            "--schematic-parity",
            "--exit-code-violations",
            "-o",
            str(report_path),
            str(board),
        ]
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        detail = result.stderr.strip()[-500:]
        if result.returncode not in (0, 5):
            raise RuntimeError(
                f"kicad-cli pcb drc exited {result.returncode}: {detail}"
            )
        if not report_path.is_file():
            raise RuntimeError(
                f"kicad-cli pcb drc produced no report: {detail}"
            )
        return parse_drc_report(report_path.read_text(encoding="utf-8"))


__all__ = [
    "DRCReport",
    "canExport",
    "can_export",
    "find_kicad_cli",
    "parse_drc_report",
    "run_drc",
]
