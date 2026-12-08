# Plan — E2 refrigeration control board build

**Goal:** A manufacturable 2-layer KiCad baseboard for the E2 refrigeration
controller, from the supplied block diagram, filed in `PCB STORAGE ROOM` with
schematic, fab package, 3D and report, DRC-clean.

## Fixed decisions (user, 2026-12-08)

- Scope: E2 control board only. Power board (3-phase in, transformer, bridge,
  caps) stays external, feeding this board.
- Unit supply: 400 V 3-phase 50 Hz. Board mains section rated 400 V
  (phase-phase) with 3.2 mm creepage; relay outputs switch 230 V
  phase-neutral control circuits.
- Controller: 40-pin plug-in module socket (DIP-40). Pinout authored from the
  I/O list and documented in `spec.md`.

## Architecture (per drawing)

- 24 VAC from T1 on J15 -> module power + relay coils.
- 230 V L/N on JP7/JP8 -> fuse F1 -> K1/K2 contacts -> JP10 defrost heater,
  JP9 evaporator fan.
- JP11/JP12/JP13 = 24 VAC coil drives from the module (condenser fan,
  liquid-line solenoid, compressor contactor).
- Sensors RT1..RT6 = 2-wire NTC on 2-pin headers, common return.
- S1/S2/S3 DIP switches + S4 rotary -> module input pins.
- J1 EXV driver, J2 diagnosis module, J5 defrost module, J12 panel display,
  J8 power-board input, S1 restart, B1 manual button.

## Steps

1. [ ] Probe footprints in the KiCad 10 library; pick every part.
2. [ ] Author spec.md (blocks, pinout, formulas, assumptions) -> build dir.
3. [ ] Write `src/ai_kicad/boards/e2_control.py`: component table, netlist,
       placement, maze router, deterministic planner, schematic writer.
4. [ ] Route, run DRC, iterate to 0 violations / 0 unconnected / 0 parity.
5. [ ] Export fab + 3D, file under `PCB STORAGE ROOM/e2-control-<stamp>`.
6. [ ] Report: DRC counts, artifacts, ordering notes, what is assumed.
