---
name: tuicad
description: >-
  Drive KiCad programmatically to take a plain board description to a
  production-ready PCB: design ops -> real pcbnew project -> schematic ->
  DRC gate -> user approval -> Gerbers/Excellon/BOM/pick-and-place + 3D,
  filed in an organized PCB STORAGE ROOM. Use this whenever you are asked
  to create, route, check, or export a PCB with KiCad, or to automate any
  part of schematic capture, footprint placement, routing, DRC repair, or
  fab export. Also use it when debugging KiCad automation code that hits
  DRC violations, schematic-parity mismatches, or shorting tracks.
---

# TUICAD

You are the planner. The pipeline is the hands. Describe the board, the
pipeline designs it, gates it, and files the fab artifacts.

## The call

    from tuicad.build import build_board

    build_board(
        intent_text,          # what the user asked for
        planner,              # object with plan(intent) -> design ops
        write_schematic,      # per board class (no schematic API exists)
        name="my-board",
        auto_approve=True,    # operator-driven runs only
    )

Launcher for the shipped 555-flasher class:

    tuicad.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in" --auto-approve

## Environment (check once, up front)

The pipeline lives in the repo at https://github.com/WhitneyTheByteWiz/tuicad
(`src/tuicad/`). Clone it or `pip install .`; tests run under KiCad's bundled
interpreter from the repo root.

- `pcbnew` imports ONLY under KiCad's bundled Python, never system Python:
  Windows `C:\Program Files\KiCad\10.0\bin\python.exe` (ignores PYTHONPATH -
  that's why tuicad.cmd exists). macOS/Linux: the `python3` shipped inside
  the KiCad app bundle / install tree.
- `kicad-cli` (same bin dir, or on PATH) is the headless interface for DRC
  and fab export. Override locations with `KICAD_PYTHON` / `KICAD_CLI`.
- KiCad 10 is the tested version.

## KiCad API reality (do not re-discover)

| Expectation | Reality | Consequence |
|---|---|---|
| Schematic API | none - pcbnew is PCB-only | author .kicad_sch as S-expressions |
| Netlist import | none | build nets directly (NETINFO_ITEM + PAD.SetNet); net names must match the schematic or --schematic-parity flags them |
| Autorouter | none scriptable | routing is computed, emitted as PCB_TRACK/PCB_VIA ops |
| DRC / fab export | CLI only | `kicad-cli ... --format json` is the machine-readable gate |
| Approval gate | not enforceable by KiCad | enforced in the pipeline (HMAC token) |

## Design ops (what you emit)

Pure dataclasses, validated atomically before anything mutates a board:

    SetBoardOutline(origin, width, height)      AddNet("/NAME")
    PlaceComponent(reference, value, footprint("Lib:Name"), position, pad_nets)
    AddTrack(net, start, end, layer)            AddVia(net, position)

Every net must be declared before use; an invalid plan leaves the project
untouched.

## Plan, then build

Fill this before emitting ops (a wrong spec is cheap to catch, DRC is not):

    Board class / functional blocks   Power tree (rails, current per rail)
    Interfaces (connectors, protocols) Constraints (size, layers, mounting)
    Part preferences / fab target

Compose from canonical topologies (USB-C power with 5.1k CC pulldowns; 555
astable; 100nF decoupling per power pin) and compute values from datasheet
formulas, recording the formula next to the value.

## The gates (the product)

1. DRC: `kicad-cli pcb drc --format json --severity-all --schematic-parity` —
   canExport only when violations, unconnected, and parity are all empty.
   Parsing fails closed.
2. Approval: HMAC-signed token bound to the exact design (board + schematic
   bytes), issued by `python -m tuicad.fab.approval <board> --schematic <sch>`,
   or `auto_approve` for operator-driven runs.

Nothing is written to disk without both. Each violation carries net names,
item type, and position — diagnose from positions. Dump real pad geometry
before hand-routing (FootprintLoad + .Pads(): numbers, positions, SMD vs
THT; THT connects on all layers, SMD needs a via to reach back copper).
Parity gotchas: schematic Footprint must be "Lib:Name" (bare name never
matches); derive in_bom from the library symbol; map every pin including
SH and control pins.

## Shipped artifacts

    PCB STORAGE ROOM/<name>-<timestamp>/
      spec.md  design/<name>.kicad_pcb .kicad_sch .kicad_pro
      fab/     Gerbers (F_Cu, B_Cu, Edge_Cuts...) .drl bom.csv pnp.csv
      3d/      <name>.glb <name>.step   report.md

Gerbers must include F_Cu.gtl, B_Cu.gbl, Edge_Cuts.gm1 and drill starting
with the Excellon M48 magic. Match artifact names by SUFFIX (board names
may contain hyphens). 3D: `kicad-cli pcb export glb|step`; raytraced render
is the GUI step.

## Use subagents to ship faster

Dispatch independent work in parallel; keep your own context for
coordination. Good dispatches:

- **Spec review** — one subagent audits your design spec (rails, current
  budget, schematic↔BOM parity) while you draft ops.
- **Fan-out boards** — one agent per board class when a job spans several
  boards; each gets the full brief and its own output dir.
- **DRC triage** — one agent diagnoses a failing DRC report (positions +
  net names) while you route or fix elsewhere.
- **Fresh-eyes review** — a subagent re-reads the finished build against
  the spec before approval; it did not write the code, so it sees what you
  can't.

Rules:

- Never two implementers on the same files — one writer per file set.
- Every subagent gets a self-contained brief: paths, acceptance criteria,
  and the exact command to verify.
- Verify subagent output yourself before trusting it — run the DRC gate,
  don't read the report and nod.
- Size the dispatch to the work: don't fan out for a 30-line fix.

## Requirements

KiCad 10 (tested), Python 3.11+, Windows (tested) or macOS/Linux (untested),
~500 MB. No API keys: you (the calling agent) are the designer, and TUICAD
holds no LLM. The shipped flasher class also runs with no key.

## Honesty

State which planner produced a build. The shipped flasher class is
script-specified — it proves the machinery, not AI design. When you (the
session agent) write the ops from the user's description, that is the AI
designing; say so plainly either way.
