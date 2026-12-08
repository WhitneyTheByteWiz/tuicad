"""E2 refrigeration control baseboard.

A deterministic planner for the E2 control board shown in the supplied wiring
diagram: a 40-pin plug-in controller module, six NTC sensor inputs, pressure
and button inputs, setting switches, option-module connectors, two power
relays and a fused 230 V mains section on a 2-layer board.

The mains section (LINE_L / LINE_N / LINE_FUSED / SW_EVAP / SW_DEFROST) is
hand-routed here because its 3.2 mm creepage is a layout decision, not
something to discover by search; everything low-voltage is maze-routed by
``ai_kicad.design.router`` with mains copper treated as a 3.2 mm keep-out.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai_kicad.design.apply import KicadProject, find_footprint_library_dir
from ai_kicad.design.drc import run_drc
from ai_kicad.design.ops import AddNet, DesignOp, PlaceComponent, SetBoardOutline, UserIntent
from ai_kicad.design.router import Pad, SeedTrack, route

BOARD_W, BOARD_H = 200.0, 140.0
INTENT = (
    "E2 refrigeration control baseboard: 40-pin plug-in controller module, "
    "six NTC sensors, pressure/button inputs, DIP and rotary setting switches, "
    "EXV/defrost/diagnosis/display connectors, two 16 A relays, fused 230 V "
    "mains section, 3.2 mm creepage, 2-layer 200x140 mm"
)

XH = "Connector_JST:JST_XH_B{n}B-XH-A_1x{n:02d}_P2.50mm_Vertical"
TB = "TerminalBlock:TerminalBlock_MaiXu_MX126-5.0-{n:02d}P_1x{n:02d}_P5.00mm"
DIP40 = "Package_DIP:DIP-40_W15.24mm_Socket"
RELAY = "Relay_THT:Relay_SPDT_Schrack-RT1-16A-FormC_RM5mm"
FUSE = "Fuse:Fuseholder_Clip-5x20mm_Keystone_3512_Inline_P23.62x7.27mm_D1.02x1.57mm_Horizontal"
MOV = "Varistor:RV_Disc_D12mm_W5.1mm_P7.5mm"
PIANO3 = "Button_Switch_THT:SW_DIP_SPSTx03_Piano_10.8x9.18mm_W7.62mm_P2.54mm"
PIANO2 = "Button_Switch_THT:SW_DIP_SPSTx02_Piano_10.8x6.64mm_W7.62mm_P2.54mm"
BUZZER = "Buzzer_Beeper:Buzzer_12x9.5RM7.6"
HOLE = "MountingHole:MountingHole_3.2mm_M3"

# 40-pin plug-in controller module pinout (authored from the I/O list).
MODULE = {
    1: "24VAC_A", 2: "24VAC_B", 3: "GND",
    4: "RT1", 5: "RT2", 6: "RT3", 7: "RT4", 8: "RT5", 9: "RT6",
    10: "SENSOR_COM",
    11: "LP_SW", 12: "HP_SW", 13: "RESTART", 14: "MANUAL",
    15: "S1_1", 16: "S1_2", 17: "S1_3",
    18: "S2_1", 19: "S2_2", 20: "S2_3",
    21: "S3_1", 22: "S3_2",
    23: "S4_1", 24: "S4_2", 25: "S4_4", 26: "S4_8",
    27: "K1_COIL", 28: "K2_COIL",
    29: "OUT_COND_FAN", 30: "OUT_LIQ_LINE", 31: "OUT_COMP",
    32: "BUZZER", 33: "MOD_TX", 34: "MOD_RX", 35: "VDISP",
    36: "EXV_A", 37: "EXV_B", 38: "EXV_C", 39: "EXV_D", 40: "DEFROST_SIG",
}

# (reference, value, footprint, position, rotation, pad->net)
PARTS = [
    ("U1", "E2_CONTROLLER_MODULE", DIP40, (78.0, 42.0), 0,
     {str(k): v for k, v in MODULE.items()}),
    # Left edge: sensors, pressure switches.
    ("J101", "RT1_COND_COIL_IN", XH.format(n=2), (14.0, 22.0), 270,
     {"1": "RT1", "2": "SENSOR_COM"}),
    ("J102", "RT2_DISCHARGE", XH.format(n=2), (14.0, 34.0), 270,
     {"1": "RT2", "2": "SENSOR_COM"}),
    ("J103", "RT3_AMBIENT", XH.format(n=2), (14.0, 46.0), 270,
     {"1": "RT3", "2": "SENSOR_COM"}),
    ("J104", "RT4_MED_COIL", XH.format(n=2), (14.0, 58.0), 270,
     {"1": "RT4", "2": "SENSOR_COM"}),
    ("J105", "RT5_PHE_VAPOR_IN", XH.format(n=2), (14.0, 70.0), 270,
     {"1": "RT5", "2": "SENSOR_COM"}),
    ("J106", "RT6_PHE_VAPOR_OUT", XH.format(n=2), (14.0, 82.0), 270,
     {"1": "RT6", "2": "SENSOR_COM"}),
    ("J3", "LOW_PRESSURE_SWITCH", XH.format(n=2), (14.0, 96.0), 270,
     {"1": "LP_SW", "2": "GND"}),
    ("J4", "HIGH_PRESSURE_SWITCH", XH.format(n=3), (14.0, 110.0), 270,
     {"1": "HP_SW", "2": "GND"}),
    # Bottom left: buttons and setting switches.
    ("J6", "RESTART_BUTTON", XH.format(n=4), (24.0, 130.0), 0,
     {"1": "RESTART", "2": "GND"}),
    ("J7", "MANUAL_BUTTON", XH.format(n=4), (44.0, 130.0), 0,
     {"1": "MANUAL", "2": "GND"}),
    ("S1", "CONDENSER_BYPASS", PIANO3, (60.0, 112.0), 0,
     {"1": "S1_1", "2": "S1_2", "3": "S1_3", "4": "GND", "5": "GND", "6": "GND"}),
    ("S2", "EVAP_FAN_MODE", PIANO3, (60.0, 124.0), 0,
     {"1": "S2_1", "2": "S2_2", "3": "S2_3", "4": "GND", "5": "GND", "6": "GND"}),
    ("S3", "COMPRESSOR_CURRENT_HI_LO", PIANO2, (104.0, 100.0), 0,
     {"1": "S3_1", "2": "S3_2", "3": "GND", "4": "GND"}),
    ("S4", "COMPRESSOR_TYPE_ROTARY", XH.format(n=5), (110.0, 66.0), 0,
     {"1": "GND", "2": "S4_1", "3": "S4_2", "4": "S4_4", "5": "S4_8"}),
    ("BZ1", "ALARM_BUZZER", BUZZER, (100.0, 130.0), 0,
     {"1": "BUZZER", "2": "GND"}),
    # Top edge: option modules and supply.
    ("J5", "DEFROST_MODULE", XH.format(n=8), (30.0, 14.0), 0,
     {"1": "DEFROST_SIG", "2": "MOD_TX", "3": "MOD_RX", "4": "VDISP", "5": "GND"}),
    ("J1", "EXV_DRIVER", XH.format(n=8), (60.0, 14.0), 0,
     {"1": "EXV_A", "2": "EXV_B", "3": "EXV_C", "4": "EXV_D",
      "5": "GND", "6": "VDISP"}),
    ("J2", "DIAGNOSIS_MODULE", XH.format(n=7), (95.0, 14.0), 0,
     {"1": "MOD_TX", "2": "MOD_RX", "3": "VDISP", "4": "GND"}),
    ("J12", "PANEL_DISPLAY", XH.format(n=4), (125.0, 14.0), 0,
     {"1": "MOD_TX", "2": "MOD_RX", "3": "VDISP", "4": "GND"}),
    ("J8", "POWER_BOARD_INPUT", XH.format(n=4), (150.0, 14.0), 0,
     {"1": "24VAC_A", "2": "24VAC_B", "3": "GND"}),
    # Right edge: contactor coils and mains.
    ("JP6", "LOW_PRESSURE_CONTROL", TB.format(n=2), (190.0, 16.0), 270,
     {"1": "OUT_COMP", "2": "COMP_SW"}),
    ("JP11", "CONDENSER_FAN_COIL", TB.format(n=2), (190.0, 30.0), 270,
     {"1": "OUT_COND_FAN", "2": "24VAC_B"}),
    ("JP12", "LIQUID_LINE_SOLENOID", TB.format(n=2), (190.0, 44.0), 270,
     {"1": "OUT_LIQ_LINE", "2": "24VAC_B"}),
    ("JP13", "COMPRESSOR_CONTACTOR", TB.format(n=2), (190.0, 58.0), 270,
     {"1": "COMP_SW", "2": "24VAC_B"}),
    ("JP8", "LIVE_IN_230V", TB.format(n=2), (190.0, 76.0), 270,
     {"1": "LINE_L", "2": "LINE_L"}),
    ("JP7", "NEUTRAL_BUS", TB.format(n=4), (190.0, 92.0), 270,
     {"1": "LINE_N", "2": "LINE_N", "3": "LINE_N", "4": "LINE_N"}),
    ("JP9", "EVAP_FAN_OUT", TB.format(n=2), (190.0, 116.0), 270,
     {"1": "SW_EVAP", "2": "SW_EVAP"}),
    ("JP10", "DEFROST_HEATER_OUT", TB.format(n=2), (190.0, 128.0), 270,
     {"1": "SW_DEFROST", "2": "SW_DEFROST"}),
    # Mains section.
    ("F1", "FUSE_5x20_T2A", FUSE, (160.0, 64.0), 270,
     {"1": "LINE_L", "2": "LINE_FUSED"}),
    ("RV1", "MOV_275VAC", MOV, (176.0, 64.0), 0,
     {"1": "LINE_L", "2": "LINE_N"}),
    ("K2", "RELAY_EVAP_FAN_16A", RELAY, (140.0, 100.0), 0,
     {"A1": "K2_COIL", "A2": "24VAC_B", "11": "LINE_FUSED", "14": "SW_EVAP"}),
    ("K1", "RELAY_DEFROST_16A", RELAY, (140.0, 124.0), 0,
     {"A1": "K1_COIL", "A2": "24VAC_B", "11": "LINE_FUSED", "14": "SW_DEFROST"}),
    # Mechanical.
    ("H1", "MOUNTING_M3", HOLE, (5.0, 5.0), 0, {}),
    ("H2", "MOUNTING_M3", HOLE, (195.0, 5.0), 0, {}),
    ("H3", "MOUNTING_M3", HOLE, (5.0, 135.0), 0, {}),
    ("H4", "MOUNTING_M3", HOLE, (195.0, 135.0), 0, {}),
]

MAINS_NETS = {"LINE_L", "LINE_N", "LINE_FUSED", "SW_EVAP", "SW_DEFROST"}
POWER_NETS = {"24VAC_A", "24VAC_B", "K1_COIL", "K2_COIL", "OUT_COND_FAN",
              "OUT_LIQ_LINE", "OUT_COMP", "COMP_SW"}
NETS = sorted({net for *_rest, pad_nets in PARTS for net in pad_nets.values()})

# Hand-routed mains: 1.2 mm tracks, 3.2 mm creepage, neutral drop on B.Cu.
MAINS_ROUTES = [
    SeedTrack("LINE_L", ((190.0, 76.0), (176.0, 76.0), (176.0, 64.0),
                         (160.0, 64.0), (160.0, 71.27)), width=1.2),
    SeedTrack("LINE_N", ((183.5, 66.3), (183.5, 92.0), (190.0, 92.0)),
              layer="B.Cu", width=1.2),
    SeedTrack("LINE_N", ((190.0, 92.0), (190.0, 107.0)), width=1.2),
    SeedTrack("LINE_FUSED", ((160.0, 80.35), (160.0, 87.62), (160.3, 92.5),
                             (160.3, 100.0), (160.3, 116.5), (160.3, 124.0)),
              width=1.2),
    SeedTrack("SW_EVAP", ((165.34, 92.5), (165.34, 100.0), (172.0, 100.0),
                          (172.0, 116.0), (190.0, 116.0), (190.0, 121.0)),
              width=1.2),
    SeedTrack("SW_DEFROST", ((165.34, 116.5), (165.34, 124.0), (176.0, 124.0),
                             (176.0, 128.0), (190.0, 128.0), (190.0, 133.0)),
              width=1.2),
]


def board_pads():
    """Every pad of every placed part, in board coordinates."""
    import pcbnew

    lib_dir = find_footprint_library_dir()
    pads = []
    for ref, _value, footprint, position, rotation, pad_nets in PARTS:
        library, name = footprint.split(":", 1)
        fp = pcbnew.FootprintLoad(str(lib_dir / f"{library}.pretty"), name)
        if fp is None:
            raise ValueError(f"footprint not found: {footprint}")
        fp.SetPosition(pcbnew.VECTOR2I(0, 0))
        fp.SetOrientationDegrees(rotation)
        for pad in fp.Pads():
            pos, size = pad.GetPosition(), pad.GetSize()
            number = pad.GetNumber()
            net = pad_nets.get(number) or f"_NC_{ref}_{number}_{len(pads)}"
            pads.append(Pad(
                ref=ref, number=number, net=net,
                x=round(position[0] + pcbnew.ToMM(pos.x), 4),
                y=round(position[1] + pcbnew.ToMM(pos.y), 4),
                w=pcbnew.ToMM(size.x), h=pcbnew.ToMM(size.y),
                tht=pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH,
            ))
    return pads


def plan_ops() -> list[DesignOp]:
    pads = board_pads()
    result = route(
        pads, width=BOARD_W, height=BOARD_H, nets=NETS,
        mains_nets=MAINS_NETS, power_nets=POWER_NETS, seeds=MAINS_ROUTES,
    )
    if result.unrouted:
        print("UNROUTED:", *result.unrouted, sep="\n  ")
    ops: list[DesignOp] = [
        SetBoardOutline(origin=(0.0, 0.0), width=BOARD_W, height=BOARD_H),
        *(AddNet(name) for name in NETS),
        *(PlaceComponent(reference=ref, value=value, footprint=footprint,
                         position=position, rotation=rotation,
                         pad_nets=dict(pad_nets))
          for ref, value, footprint, position, rotation, pad_nets in PARTS),
        *result.tracks,
        *result.vias,
    ]
    print(f"ops: {len(PARTS)} parts, {len(NETS)} nets, "
          f"{len(result.tracks)} tracks, {len(result.vias)} vias")
    return ops


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(Path(__file__).resolve().parents[3]
                                             / "out" / "e2-control"))
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    board = out / "e2-control.kicad_pcb"

    from ai_kicad.agent.loop import run_design_loop

    class Planner:
        def plan(self, intent: UserIntent):
            return plan_ops()

    project = KicadProject(board)
    run_design_loop(UserIntent(INTENT), project, Planner())
    project.save()
    print(f"board: {board}")
    drc = run_drc(project)
    print(f"DRC: {len(drc.violations)} violations, "
          f"{len(drc.unconnected_items)} unconnected, "
          f"{len(drc.schematic_parity)} parity")
    import json

    (out / "drc.json").write_text(json.dumps({
        "violations": list(drc.violations),
        "unconnected_items": list(drc.unconnected_items),
        "schematic_parity": list(drc.schematic_parity),
    }, indent=2, default=str), encoding="utf-8")
    if args.preview:
        from ai_kicad.boards.e2_preview import render

        render(board, out / "e2-control.png")
        print(f"preview: {out / 'e2-control.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
