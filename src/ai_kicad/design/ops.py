"""Declarative design operations produced by the agent from user intent.

Ops are pure data and never import KiCad. :func:`ai_kicad.design.apply.apply_ops`
turns them into mutations on a KiCad project handle.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Sequence, TypeAlias

Point: TypeAlias = tuple[float, float]


def _check_point(value: Point, field_name: str) -> None:
    if len(value) != 2:
        raise ValueError(f"{field_name} must be an (x, y) pair")
    if not all(isinstance(coord, (int, float)) for coord in value):
        raise ValueError(f"{field_name} coordinates must be numbers")


@dataclass(frozen=True)
class UserIntent:
    """A plain-English description of the board the user wants."""

    description: str

    def __post_init__(self) -> None:
        if not self.description.strip():
            raise ValueError("UserIntent.description must not be empty")


@dataclass(frozen=True)
class SetBoardOutline:
    """Set the rectangular board outline on the Edge.Cuts layer."""

    origin: Point = (0.0, 0.0)
    width: float = 100.0
    height: float = 80.0
    line_width: float = 0.1

    def __post_init__(self) -> None:
        _check_point(self.origin, "origin")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("board width and height must be positive")
        if self.line_width <= 0:
            raise ValueError("board outline line_width must be positive")


@dataclass(frozen=True)
class AddNet:
    """Declare a net by name; other ops reference nets by this name."""

    name: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("net name must not be empty")


@dataclass(frozen=True)
class PlaceComponent:
    """Place a footprint and assign its pads to declared nets."""

    reference: str
    value: str
    footprint: str
    position: Point
    rotation: float = 0.0
    layer: str = "F.Cu"
    pad_nets: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.reference.strip():
            raise ValueError("component reference must not be empty")
        if not self.value.strip():
            raise ValueError("component value must not be empty")
        library, separator, name = self.footprint.partition(":")
        if not separator or not library or not name:
            raise ValueError(
                f"footprint must be 'Library:Footprint', got {self.footprint!r}"
            )
        _check_point(self.position, "position")
        if not self.layer:
            raise ValueError("component layer must not be empty")
        for pad, net in self.pad_nets.items():
            if not pad or not net:
                raise ValueError("pad_nets keys and values must not be empty")


@dataclass(frozen=True)
class AddTrack:
    """Add a straight copper track segment on one layer."""

    net: str
    start: Point
    end: Point
    layer: str = "F.Cu"
    width: float = 0.25

    def __post_init__(self) -> None:
        if not self.net.strip():
            raise ValueError("track net must not be empty")
        _check_point(self.start, "start")
        _check_point(self.end, "end")
        if not self.layer:
            raise ValueError("track layer must not be empty")
        if self.width <= 0:
            raise ValueError("track width must be positive")


@dataclass(frozen=True)
class AddVia:
    """Add a plated through-hole connecting two copper layers."""

    net: str
    position: Point
    diameter: float = 0.8
    drill: float = 0.4
    layers: tuple[str, str] = ("F.Cu", "B.Cu")

    def __post_init__(self) -> None:
        if not self.net.strip():
            raise ValueError("via net must not be empty")
        _check_point(self.position, "position")
        if self.drill <= 0:
            raise ValueError("via drill must be positive")
        if self.diameter <= self.drill:
            raise ValueError("via diameter must be larger than its drill")
        if len(self.layers) != 2 or self.layers[0] == self.layers[1]:
            raise ValueError("via layers must be two distinct layer names")


DesignOp: TypeAlias = SetBoardOutline | AddNet | PlaceComponent | AddTrack | AddVia
DesignOps: TypeAlias = Sequence[DesignOp]

__all__ = [
    "AddNet",
    "AddTrack",
    "AddVia",
    "DesignOp",
    "DesignOps",
    "PlaceComponent",
    "Point",
    "SetBoardOutline",
    "UserIntent",
]
