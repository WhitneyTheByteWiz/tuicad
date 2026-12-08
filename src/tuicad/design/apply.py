"""Apply declarative design ops to a KiCad project handle.

``apply_ops`` is the mutation layer: it validates a plan and dispatches each op
to a :class:`ProjectHandle`. Tests use a fake handle; :class:`KicadProject` is
the real handle backed by KiCad's bundled ``pcbnew`` module.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Protocol, Sequence, runtime_checkable

from tuicad.design.ops import (
    AddNet,
    AddTrack,
    AddVia,
    DesignOp,
    PlaceComponent,
    Point,
    SetBoardOutline,
)

_SUPPORTED_OPS = (SetBoardOutline, AddNet, PlaceComponent, AddTrack, AddVia)


@runtime_checkable
class ProjectHandle(Protocol):
    """The mutations the apply layer needs from a KiCad project."""

    def set_board_outline(
        self,
        *,
        origin: Point,
        width: float,
        height: float,
        line_width: float,
    ) -> None: ...

    def add_net(self, *, name: str) -> None: ...

    def place_component(
        self,
        *,
        reference: str,
        value: str,
        footprint: str,
        position: Point,
        rotation: float,
        layer: str,
        pad_nets: Mapping[str, str],
    ) -> None: ...

    def add_track(
        self,
        *,
        net: str,
        start: Point,
        end: Point,
        layer: str,
        width: float,
    ) -> None: ...

    def add_via(
        self,
        *,
        net: str,
        position: Point,
        diameter: float,
        drill: float,
        layers: tuple[str, str],
    ) -> None: ...


@dataclass(frozen=True)
class AppliedDesign:
    """Summary of the mutations applied to a project."""

    operations: int
    nets: tuple[str, ...]
    components: tuple[str, ...]
    tracks: int
    vias: int


def _referenced_nets(op: DesignOp) -> tuple[str, ...]:
    if isinstance(op, PlaceComponent):
        return tuple(op.pad_nets.values())
    if isinstance(op, (AddTrack, AddVia)):
        return (op.net,)
    return ()


def apply_ops(project: ProjectHandle, ops: Sequence[DesignOp]) -> AppliedDesign:
    """Validate ``ops`` and apply them to ``project`` in order.

    Validation happens before any mutation, so an invalid plan leaves the
    project untouched. Every net referenced by a component pad, track, or via
    must be declared by an *earlier* :class:`AddNet` op, matching the order in
    which the handle needs its nets. Errors raised by the handle itself while
    dispatching a valid op (unknown layer, missing footprint) propagate; the
    apply layer does not roll back handle mutations.
    """
    plan = tuple(ops)

    for index, op in enumerate(plan):
        if not isinstance(op, _SUPPORTED_OPS):
            raise TypeError(
                f"operation {index} has unsupported type {type(op).__name__!r}"
            )

    all_declared_nets = {op.name for op in plan if isinstance(op, AddNet)}
    declared_nets: set[str] = set()
    for index, op in enumerate(plan):
        if isinstance(op, AddNet):
            declared_nets.add(op.name)
            continue
        for net in _referenced_nets(op):
            if net not in declared_nets:
                where = (
                    "declared later in the plan"
                    if net in all_declared_nets
                    else "never declared"
                )
                raise ValueError(
                    f"operation {index} ({type(op).__name__}) references "
                    f"undeclared net {net!r} at this point ({where}); "
                    "every net must be declared by an earlier AddNet op"
                )

    # Footprint libraries exist or they do not; check the whole plan before
    # mutating anything so a bad library name is a validation error (the
    # the calling agent can act on it), not a half-applied board.
    library_dir = getattr(project, "footprint_library_dir", None)
    if library_dir is not None:
        for index, op in enumerate(plan):
            if isinstance(op, PlaceComponent):
                lib_name = op.footprint.split(":", 1)[0]
                if not (Path(library_dir) / f"{lib_name}.pretty").is_dir():
                    raise ValueError(
                        f"operation {index} (PlaceComponent {op.reference!r}) "
                        f"needs footprint {op.footprint!r} but library "
                        f"{lib_name!r} is not installed in {library_dir}"
                    )

    nets: list[str] = []
    components: list[str] = []
    tracks = 0
    vias = 0

    for op in plan:
        if isinstance(op, SetBoardOutline):
            project.set_board_outline(
                origin=op.origin,
                width=op.width,
                height=op.height,
                line_width=op.line_width,
            )
        elif isinstance(op, AddNet):
            project.add_net(name=op.name)
            nets.append(op.name)
        elif isinstance(op, PlaceComponent):
            project.place_component(
                reference=op.reference,
                value=op.value,
                footprint=op.footprint,
                position=op.position,
                rotation=op.rotation,
                layer=op.layer,
                pad_nets=dict(op.pad_nets),
            )
            components.append(op.reference)
        elif isinstance(op, AddTrack):
            project.add_track(
                net=op.net,
                start=op.start,
                end=op.end,
                layer=op.layer,
                width=op.width,
            )
            tracks += 1
        elif isinstance(op, AddVia):
            project.add_via(
                net=op.net,
                position=op.position,
                diameter=op.diameter,
                drill=op.drill,
                layers=op.layers,
            )
            vias += 1

    return AppliedDesign(
        operations=len(plan),
        nets=tuple(nets),
        components=tuple(components),
        tracks=tracks,
        vias=vias,
    )


def _version_key(path: Path) -> tuple[int, ...]:
    # <root>/<version>/share/kicad/footprints -> version directory name
    version_dir = path.parents[2].name
    parts = re.findall(r"\d+", version_dir)
    return tuple(int(part) for part in parts) or (0,)


def find_footprint_library_dir() -> Path:
    """Locate the installed KiCad footprint libraries.

    ``KICAD_FOOTPRINT_DIR`` overrides discovery. Otherwise the newest
    ``<KiCad>/<version>/share/kicad/footprints`` directory is used.
    """
    override = os.environ.get("KICAD_FOOTPRINT_DIR")
    if override:
        path = Path(override)
        if not path.is_dir():
            raise FileNotFoundError(
                f"KICAD_FOOTPRINT_DIR={override!r} is not a directory"
            )
        return path

    candidates: list[Path] = _footprint_candidates()
    if not candidates:
        raise FileNotFoundError(
            "KiCad footprint libraries not found; set KICAD_FOOTPRINT_DIR "
            "or KICAD_SHARE_DIR (the directory containing share/kicad)"
        )
    return sorted(candidates, key=_version_key)[-1]


def _library_candidates(kind: str) -> list[Path]:
    """Candidate directories for a KiCad asset tree (``kind`` is
    ``footprints`` or ``symbols``), across Windows, macOS and Linux."""
    override = os.environ.get("KICAD_SHARE_DIR")
    candidates: list[Path] = []
    if override:
        base = Path(override)
        for sub in (base / "share" / "kicad" / kind, base / kind):
            if sub.is_dir():
                candidates.append(sub)
    # Windows: <root>/<version>/share/kicad/<kind>
    for root in (
        Path(r"C:\Program Files\KiCad"),
        Path(r"C:\Program Files (x86)\KiCad"),
    ):
        if root.is_dir():
            candidates += [
                path
                for path in root.glob(f"*/share/kicad/{kind}")
                if path.is_dir()
            ]
    # macOS: the KiCad app bundle
    mac_root = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport")
    for path in (mac_root / kind, mac_root / "kicad" / kind):
        if path.is_dir():
            candidates.append(path)
    # Linux: distro packages on the filesystem (PATH is not used for data)
    for path in (
        Path(f"/usr/share/kicad/{kind}"),
        Path(f"/usr/local/share/kicad/{kind}"),
        Path(f"/usr/share/kicad/kicad/{kind}"),
    ):
        if path.is_dir():
            candidates.append(path)
    return candidates


def _footprint_candidates() -> list[Path]:
    return _library_candidates("footprints")


def find_symbol_library_dir() -> Path:
    """Locate the installed KiCad symbol libraries.

    ``KICAD_SYMBOL_DIR`` overrides discovery; otherwise the same per-OS
    search as :func:`find_footprint_library_dir` is used.
    """
    override = os.environ.get("KICAD_SYMBOL_DIR")
    if override:
        path = Path(override)
        if not path.is_dir():
            raise FileNotFoundError(
                f"KICAD_SYMBOL_DIR={override!r} is not a directory"
            )
        return path
    candidates = _library_candidates("symbols")
    if not candidates:
        raise FileNotFoundError(
            "KiCad symbol libraries not found; set KICAD_SYMBOL_DIR "
            "or KICAD_SHARE_DIR (the directory containing share/kicad)"
        )
    return sorted(candidates, key=_version_key)[-1]


class KicadProject:
    """Real project handle backed by KiCad's bundled ``pcbnew`` module.

    Opens the board at ``path``, creating a new one when the file does not
    exist (and a sibling ``.kicad_pro`` if absent). An existing board is
    loaded, never replaced - reopening a project to re-run DRC or re-export
    must not destroy the design. Must be constructed with KiCad's bundled
    Python; importing this module does not require ``pcbnew``.
    """

    def __init__(
        self,
        path: str | Path,
        footprint_lib_dir: str | Path | None = None,
    ) -> None:
        import pcbnew  # noqa: PLC0415 - bundled interpreter only

        self._pcbnew = pcbnew
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # An existing board is loaded, never replaced: silently starting
        # a fresh board over a saved design would destroy it.
        self._board = (
            pcbnew.LoadBoard(str(self.path))
            if self.path.exists()
            else pcbnew.NewBoard(str(self.path))
        )
        self._nets: dict[str, object] = {}
        self._footprint_lib_dir = (
            Path(footprint_lib_dir)
            if footprint_lib_dir is not None
            else find_footprint_library_dir()
        )
        self._write_project_file()

    @property
    def footprint_library_dir(self) -> Path:
        """The installed footprint library directory (apply pre-validates
        every plan's libraries against it before mutating the board)."""
        return self._footprint_lib_dir

    def _write_project_file(self) -> None:
        project_path = self.path.with_suffix(".kicad_pro")
        if project_path.exists():
            return
        project_path.write_text(
            json.dumps(
                {
                    "meta": {"filename": project_path.name, "version": 1},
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

    def _mm(self, value: float) -> int:
        return self._pcbnew.FromMM(value)

    def _layer(self, name: str) -> int:
        layer = self._board.GetLayerID(name)
        if layer < 0:
            raise ValueError(f"unknown board layer {name!r}")
        return layer

    def _net(self, name: str) -> object:
        try:
            return self._nets[name]
        except KeyError:
            raise ValueError(f"net {name!r} has not been added") from None

    def set_board_outline(
        self,
        *,
        origin: Point,
        width: float,
        height: float,
        line_width: float,
    ) -> None:
        x0, y0 = origin
        corners = [
            (x0, y0),
            (x0 + width, y0),
            (x0 + width, y0 + height),
            (x0, y0 + height),
        ]
        edge_cuts = self._layer("Edge.Cuts")
        for start, end in zip(corners, corners[1:] + corners[:1]):
            segment = self._pcbnew.PCB_SHAPE(self._board)
            segment.SetShape(self._pcbnew.SHAPE_T_SEGMENT)
            segment.SetStart(self._pcbnew.VECTOR2I(self._mm(start[0]), self._mm(start[1])))
            segment.SetEnd(self._pcbnew.VECTOR2I(self._mm(end[0]), self._mm(end[1])))
            segment.SetLayer(edge_cuts)
            segment.SetWidth(self._mm(line_width))
            self._board.Add(segment)

    def add_net(self, *, name: str) -> None:
        if name in self._nets:
            return
        net = self._pcbnew.NETINFO_ITEM(self._board, name)
        self._board.Add(net)
        self._nets[name] = net

    def place_component(
        self,
        *,
        reference: str,
        value: str,
        footprint: str,
        position: Point,
        rotation: float,
        layer: str,
        pad_nets: Mapping[str, str],
    ) -> None:
        library, name = footprint.split(":", 1)
        lib_path = self._footprint_lib_dir / f"{library}.pretty"
        # Check the library directory first: FootprintLoad guesses its IO
        # plugin from the path and surfaces a missing library as a None
        # plugin ('NoneType' object has no attribute 'FootprintLoad') -
        # an AttributeError, not the clean "not found" error this raises.
        if not lib_path.is_dir():
            installed = ", ".join(
                sorted(p.name for p in self._footprint_lib_dir.glob("*.pretty"))[:8]
            )
            raise ValueError(
                f"footprint library {library!r} is not installed in "
                f"{self._footprint_lib_dir} (have: {installed}, ...)"
            )
        loaded = self._pcbnew.FootprintLoad(str(lib_path), name)
        if loaded is None:
            raise ValueError(
                f"footprint {footprint!r} not found in {self._footprint_lib_dir}"
            )
        loaded.SetFPID(self._pcbnew.LIB_ID(library, name))
        loaded.SetReference(reference)
        loaded.SetValue(value)
        loaded.SetPosition(
            self._pcbnew.VECTOR2I(self._mm(position[0]), self._mm(position[1]))
        )
        loaded.SetOrientationDegrees(rotation)
        loaded.SetLayer(self._layer(layer))
        self._board.Add(loaded)
        for pad in loaded.Pads():
            net_name = pad_nets.get(pad.GetNumber())
            if net_name is not None:
                pad.SetNet(self._net(net_name))

    def add_track(
        self,
        *,
        net: str,
        start: Point,
        end: Point,
        layer: str,
        width: float,
    ) -> None:
        track = self._pcbnew.PCB_TRACK(self._board)
        track.SetStart(self._pcbnew.VECTOR2I(self._mm(start[0]), self._mm(start[1])))
        track.SetEnd(self._pcbnew.VECTOR2I(self._mm(end[0]), self._mm(end[1])))
        track.SetWidth(self._mm(width))
        track.SetLayer(self._layer(layer))
        track.SetNet(self._net(net))
        self._board.Add(track)

    def add_via(
        self,
        *,
        net: str,
        position: Point,
        diameter: float,
        drill: float,
        layers: tuple[str, str],
    ) -> None:
        via = self._pcbnew.PCB_VIA(self._board)
        via.SetPosition(
            self._pcbnew.VECTOR2I(self._mm(position[0]), self._mm(position[1]))
        )
        via.SetDrill(self._mm(drill))
        via.SetWidth(self._mm(diameter))
        via.SetLayerPair(self._layer(layers[0]), self._layer(layers[1]))
        via.SetNet(self._net(net))
        self._board.Add(via)

    def save(self) -> Path:
        """Build connectivity and write the board to disk."""
        self._board.BuildConnectivity()
        self._pcbnew.SaveBoard(str(self.path), self._board)
        return self.path


__all__ = [
    "AppliedDesign",
    "KicadProject",
    "ProjectHandle",
    "apply_ops",
    "find_footprint_library_dir",
    "find_symbol_library_dir",
]
