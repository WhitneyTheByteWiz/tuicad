"""Tests for applying design ops to a KiCad project handle."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ai_kicad.design.apply import AppliedDesign, apply_ops
from ai_kicad.design.ops import (
    AddNet,
    AddTrack,
    AddVia,
    PlaceComponent,
    SetBoardOutline,
)


class FakeProject:
    """Records the mutations apply_ops performs on a KiCad project."""

    def __init__(self) -> None:
        self.outline: dict | None = None
        self.nets: list[str] = []
        self.components: dict[str, dict] = {}
        self.tracks: list[dict] = []
        self.vias: list[dict] = []

    def set_board_outline(
        self,
        *,
        origin: tuple[float, float],
        width: float,
        height: float,
        line_width: float,
    ) -> None:
        self.outline = {
            "origin": origin,
            "width": width,
            "height": height,
            "line_width": line_width,
        }

    def add_net(self, *, name: str) -> None:
        self.nets.append(name)

    def place_component(
        self,
        *,
        reference: str,
        value: str,
        footprint: str,
        position: tuple[float, float],
        rotation: float,
        layer: str,
        pad_nets: dict[str, str],
    ) -> None:
        self.components[reference] = {
            "value": value,
            "footprint": footprint,
            "position": position,
            "rotation": rotation,
            "layer": layer,
            "pad_nets": dict(pad_nets),
        }

    def add_track(
        self,
        *,
        net: str,
        start: tuple[float, float],
        end: tuple[float, float],
        layer: str,
        width: float,
    ) -> None:
        self.tracks.append(
            {"net": net, "start": start, "end": end, "layer": layer, "width": width}
        )

    def add_via(
        self,
        *,
        net: str,
        position: tuple[float, float],
        diameter: float,
        drill: float,
        layers: tuple[str, str],
    ) -> None:
        self.vias.append(
            {
                "net": net,
                "position": position,
                "diameter": diameter,
                "drill": drill,
                "layers": layers,
            }
        )


class OrderSensitiveFakeProject(FakeProject):
    """Fake that enforces the same preconditions as ``KicadProject``.

    Nets must be added before use, layers must exist, and footprints must be
    available in the library. Recorded state is inherited from ``FakeProject``
    so tests can also assert that a rejected plan changed nothing.
    """

    layers = frozenset({"F.Cu", "B.Cu", "Edge.Cuts"})
    footprints = frozenset(
        {
            "Resistor_SMD:R_0805_2012Metric",
            "LED_SMD:LED_0805_2012Metric",
        }
    )

    def _net(self, name: str) -> None:
        if name not in self.nets:
            raise ValueError(f"net {name!r} has not been added")

    def _layer(self, name: str) -> None:
        if name not in self.layers:
            raise ValueError(f"unknown board layer {name!r}")

    def _footprint(self, name: str) -> None:
        if name not in self.footprints:
            raise ValueError(f"footprint {name!r} not found")

    def place_component(
        self,
        *,
        reference: str,
        value: str,
        footprint: str,
        position: tuple[float, float],
        rotation: float,
        layer: str,
        pad_nets: dict[str, str],
    ) -> None:
        self._footprint(footprint)
        self._layer(layer)
        for net in pad_nets.values():
            self._net(net)
        super().place_component(
            reference=reference,
            value=value,
            footprint=footprint,
            position=position,
            rotation=rotation,
            layer=layer,
            pad_nets=pad_nets,
        )

    def add_track(
        self,
        *,
        net: str,
        start: tuple[float, float],
        end: tuple[float, float],
        layer: str,
        width: float,
    ) -> None:
        self._layer(layer)
        self._net(net)
        super().add_track(net=net, start=start, end=end, layer=layer, width=width)

    def add_via(
        self,
        *,
        net: str,
        position: tuple[float, float],
        diameter: float,
        drill: float,
        layers: tuple[str, str],
    ) -> None:
        for layer in layers:
            self._layer(layer)
        self._net(net)
        super().add_via(
            net=net,
            position=position,
            diameter=diameter,
            drill=drill,
            layers=layers,
        )


class ApplyOpsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = FakeProject()

    def test_apply_ops_updates_fake_project(self) -> None:
        ops = [
            SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
            AddNet("VCC"),
            AddNet("GND"),
            AddNet("LED_A"),
            PlaceComponent(
                reference="R1",
                value="1k",
                footprint="Resistor_SMD:R_0805_2012Metric",
                position=(60.0, 60.0),
                pad_nets={"1": "VCC", "2": "LED_A"},
            ),
            PlaceComponent(
                reference="D1",
                value="LED",
                footprint="LED_SMD:LED_0805_2012Metric",
                position=(80.0, 60.0),
                pad_nets={"1": "LED_A", "2": "GND"},
            ),
            AddTrack(net="LED_A", start=(61.0, 60.0), end=(79.0, 60.0)),
            AddVia(net="VCC", position=(58.0, 60.0)),
        ]

        applied = apply_ops(self.project, ops)

        self.assertEqual(
            self.project.outline,
            {
                "origin": (50.0, 50.0),
                "width": 40.0,
                "height": 30.0,
                "line_width": 0.1,
            },
        )
        self.assertEqual(self.project.nets, ["VCC", "GND", "LED_A"])
        self.assertEqual(
            self.project.components["R1"],
            {
                "value": "1k",
                "footprint": "Resistor_SMD:R_0805_2012Metric",
                "position": (60.0, 60.0),
                "rotation": 0.0,
                "layer": "F.Cu",
                "pad_nets": {"1": "VCC", "2": "LED_A"},
            },
        )
        self.assertEqual(
            self.project.components["D1"]["pad_nets"], {"1": "LED_A", "2": "GND"}
        )
        self.assertEqual(
            self.project.tracks,
            [
                {
                    "net": "LED_A",
                    "start": (61.0, 60.0),
                    "end": (79.0, 60.0),
                    "layer": "F.Cu",
                    "width": 0.25,
                }
            ],
        )
        self.assertEqual(
            self.project.vias,
            [
                {
                    "net": "VCC",
                    "position": (58.0, 60.0),
                    "diameter": 0.8,
                    "drill": 0.4,
                    "layers": ("F.Cu", "B.Cu"),
                }
            ],
        )
        self.assertEqual(
            applied,
            AppliedDesign(
                operations=8,
                nets=("VCC", "GND", "LED_A"),
                components=("R1", "D1"),
                tracks=1,
                vias=1,
            ),
        )

    def test_apply_ops_rejects_undeclared_net(self) -> None:
        ops = [AddTrack(net="UNDECLARED", start=(0.0, 0.0), end=(1.0, 1.0))]

        with self.assertRaisesRegex(ValueError, "UNDECLARED"):
            apply_ops(self.project, ops)

        self.assertEqual(self.project.tracks, [])

    def test_apply_ops_rejects_unknown_operation(self) -> None:
        with self.assertRaisesRegex(TypeError, "object"):
            apply_ops(self.project, [object()])  # type: ignore[list-item]


class OrderSensitiveApplyTests(unittest.TestCase):
    """Regression tests for the order in which nets are declared and used."""

    def setUp(self) -> None:
        self.project = OrderSensitiveFakeProject()

    def test_apply_ops_rejects_net_reference_before_declaration(self) -> None:
        ops = [
            SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
            AddTrack(net="LATE", start=(61.0, 60.0), end=(79.0, 60.0)),
            AddNet("LATE"),
        ]

        with self.assertRaisesRegex(ValueError, "undeclared net 'LATE'"):
            apply_ops(self.project, ops)

        # A net declared later must not survive validation and then fail during
        # dispatch, after earlier ops have already mutated the project.
        self.assertIsNone(self.project.outline)
        self.assertEqual(self.project.nets, [])
        self.assertEqual(self.project.tracks, [])

    def test_apply_ops_rejects_pad_and_via_net_before_declaration(self) -> None:
        late_refs = (
            PlaceComponent(
                reference="R1",
                value="1k",
                footprint="Resistor_SMD:R_0805_2012Metric",
                position=(60.0, 60.0),
                pad_nets={"1": "LATE"},
            ),
            AddVia(net="LATE", position=(58.0, 60.0)),
        )
        for op in late_refs:
            with self.subTest(op=type(op).__name__):
                project = OrderSensitiveFakeProject()
                with self.assertRaisesRegex(ValueError, "undeclared net 'LATE'"):
                    apply_ops(project, [op, AddNet("LATE")])
                self.assertEqual(project.nets, [])
                self.assertEqual(project.components, {})
                self.assertEqual(project.vias, [])

    def test_apply_ops_accepts_net_declared_before_references(self) -> None:
        ops = [
            AddNet("EARLY"),
            AddTrack(net="EARLY", start=(61.0, 60.0), end=(79.0, 60.0)),
            AddVia(net="EARLY", position=(58.0, 60.0)),
            PlaceComponent(
                reference="R1",
                value="1k",
                footprint="Resistor_SMD:R_0805_2012Metric",
                position=(60.0, 60.0),
                pad_nets={"1": "EARLY"},
            ),
        ]

        applied = apply_ops(self.project, ops)

        self.assertEqual(applied.nets, ("EARLY",))
        self.assertEqual(applied.tracks, 1)
        self.assertEqual(applied.vias, 1)
        self.assertEqual(applied.components, ("R1",))

    def test_fake_handle_rejects_undeclared_net(self) -> None:
        with self.assertRaisesRegex(ValueError, "net 'MISSING' has not been added"):
            self.project.add_track(
                net="MISSING",
                start=(0.0, 0.0),
                end=(1.0, 1.0),
                layer="F.Cu",
                width=0.25,
            )
        self.assertEqual(self.project.tracks, [])

    def test_fake_handle_rejects_unknown_layer(self) -> None:
        self.project.add_net(name="VCC")
        with self.assertRaisesRegex(ValueError, "unknown board layer 'NoSuchLayer'"):
            self.project.add_track(
                net="VCC",
                start=(0.0, 0.0),
                end=(1.0, 1.0),
                layer="NoSuchLayer",
                width=0.25,
            )
        with self.assertRaisesRegex(ValueError, "unknown board layer 'NoSuchLayer'"):
            self.project.place_component(
                reference="R1",
                value="1k",
                footprint="Resistor_SMD:R_0805_2012Metric",
                position=(60.0, 60.0),
                rotation=0.0,
                layer="NoSuchLayer",
                pad_nets={},
            )
        with self.assertRaisesRegex(ValueError, "unknown board layer 'NoSuchLayer'"):
            self.project.add_via(
                net="VCC",
                position=(58.0, 60.0),
                diameter=0.8,
                drill=0.4,
                layers=("F.Cu", "NoSuchLayer"),
            )
        self.assertEqual(self.project.tracks, [])
        self.assertEqual(self.project.components, {})
        self.assertEqual(self.project.vias, [])

    def test_fake_handle_rejects_unknown_footprint(self) -> None:
        with self.assertRaisesRegex(ValueError, "footprint 'Missing:Part' not found"):
            self.project.place_component(
                reference="R1",
                value="1k",
                footprint="Missing:Part",
                position=(60.0, 60.0),
                rotation=0.0,
                layer="F.Cu",
                pad_nets={},
            )
        self.assertEqual(self.project.components, {})

    def test_apply_ops_propagates_handle_failures(self) -> None:
        with self.subTest(failure="unknown layer"):
            with self.assertRaisesRegex(ValueError, "unknown board layer"):
                apply_ops(
                    self.project,
                    [
                        AddNet("VCC"),
                        AddTrack(
                            net="VCC",
                            start=(0.0, 0.0),
                            end=(1.0, 1.0),
                            layer="NoSuchLayer",
                        ),
                    ],
                )
        with self.subTest(failure="footprint not found"):
            with self.assertRaisesRegex(ValueError, "footprint.*not found"):
                apply_ops(
                    self.project,
                    [
                        PlaceComponent(
                            reference="R1",
                            value="1k",
                            footprint="Missing:Part",
                            position=(60.0, 60.0),
                            pad_nets={},
                        )
                    ],
                )


class FootprintLibraryPreValidationTests(unittest.TestCase):
    """A plan naming a library that is not installed must fail as a
    validation error (the repair loop can fix it), before any mutation -
    measured regression: LLM planners name 'Timer' for a 555, a library
    KiCad 10 no longer ships, and FootprintLoad then crashes with a
    NoneType plugin error instead of 'not found'."""

    def test_missing_library_is_rejected_before_any_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library_dir = Path(tmp)
            (library_dir / "Resistor_SMD.pretty").mkdir()
            project = OrderSensitiveFakeProject()
            project.footprint_library_dir = library_dir

            ops = [
                SetBoardOutline(origin=(50.0, 50.0), width=40.0, height=30.0),
                AddNet("VCC"),
                PlaceComponent(
                    reference="U1",
                    value="NE555",
                    footprint="Timer:NE555P",
                    position=(60.0, 60.0),
                ),
            ]
            with self.assertRaisesRegex(
                ValueError, "library 'Timer' is not installed"
            ):
                apply_ops(project, ops)

            self.assertIsNone(project.outline)
            self.assertEqual(project.nets, [])
            self.assertEqual(project.components, {})

    def test_installed_library_passes_the_precheck(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library_dir = Path(tmp)
            (library_dir / "Resistor_SMD.pretty").mkdir()
            project = OrderSensitiveFakeProject()
            project.footprint_library_dir = library_dir

            applied = apply_ops(
                project,
                [
                    AddNet("VCC"),
                    PlaceComponent(
                        reference="R1",
                        value="1k",
                        footprint="Resistor_SMD:R_0805_2012Metric",
                        position=(60.0, 60.0),
                        pad_nets={"1": "VCC"},
                    ),
                ],
            )
            self.assertEqual(applied.components, ("R1",))


if __name__ == "__main__":
    unittest.main()
