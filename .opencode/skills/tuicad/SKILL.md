---
name: tuicad
description: >-
  TUICAD connects your terminal agent to real KiCad end to end: plain-English
  intent -> design ops -> real pcbnew project -> schematic -> DRC gate ->
  user approval -> Gerbers/Excellon/BOM/pick-and-place + 3D, filed in an
  organized PCB STORAGE ROOM. Use this whenever you are asked to create,
  route, check, or export a PCB with KiCad, or to automate schematic capture,
  footprint placement, routing, DRC repair, or fab export. Also use it when
  debugging KiCad automation that hits DRC violations, schematic-parity
  mismatches, or shorting tracks. Designed for an agent that asks for paths
  and probes before building; nothing hardcoded to one machine or OS.
---

# TUICAD

You are the designer. TUICAD is the hands and the gates. The user
describes the board in plain English; you decide the circuit; the pipeline
builds it in real KiCad, gates it, and files the fab artifacts. No hosted
LLM and no API keys live inside TUICAD - the intelligence is you.

## Install once

1. KiCad 10 (free, https://www.kicad.org) - Windows tested; macOS/Linux are
   supported through discovery (kicad-cli and pcbnew are located per OS)
   but are not yet release-tested. Report anything that mismatches instead
   of improvising.
2. The repo: clone https://github.com/WhitneyTheByteWiz/tuicad (or copy the
   package from it). Everything runs locally; there is no service to reach.

## Environment: locate KiCad (do this first, every time)

`pcbnew` imports ONLY under KiCad's own Python; `kicad-cli` is a normal
binary. Order of resolution:

1. **Env overrides** (always honour these if set):
   `KICAD_PYTHON` (interpreter where `import pcbnew` works),
   `KICAD_BIN` (dir containing kicad-cli),
   `KICAD_FOOTPRINT_DIR`, `KICAD_SYMBOL_DIR`, `KICAD_SHARE_DIR`
   (the dir that contains `share/kicad`).
2. **PATH**: `kicad-cli` on PATH (typical on Linux and on macOS when added).
3. **Windows**: `C:\Program Files\KiCad\<version>\bin\kicad-cli.exe`;
   pcbnew via `C:\Program Files\KiCad\10.0\bin\python.exe` (ignores
   PYTHONPATH - that is why the tuicad.cmd launcher exists).
4. **macOS**: `/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli`;
   pcbnew via `python3 -c "import pcbnew"` or the Python inside the app
   bundle. If neither imports, say so and stop - do not invent a path.
5. **Linux**: `kicad-cli` from the distro package; `python3-pcbnew`
   (Debian/Ubuntu, part of the kicad package) enables system `import pcbnew`.
   Flatpak: `flatpak run --command=kicad-cli org.kicad.KiCad`.

Probe before the first build:

    kicad-cli version                                   # or /full/path/to/kicad-cli
    python -c "import pcbnew; print(pcbnew.GetBuildVersion())"   # under the KiCad interpreter

If a probe fails, report exactly which one and why; never write board data
against a stub interpreter.

## Understand the user before you design

A wrong brief is cheap to catch here and expensive to catch in DRC. Before
emitting ops, fill this spec - ask only what the user has not already
given, in at most 3-5 questions, then read the filled spec back and get a
yes:

- **Rails and power**: input source, voltage, current budget, required rails
- **Interfaces**: connectors, protocols, logic levels, what is on the other end
- **Loads and signals**: MCU/radio class, analog vs digital, current per rail
- **Constraints**: layers, outline/size, mounting holes, environment, and -
  if mains appears - the creepage/clearance target and isolation approach.
  Never improvise mains spacing; when it is unspecified, ask.
- **Part preferences and fab target**: SMD vs through-hole, fab house,
  volume/cost trade

Record assumptions explicitly next to the values you derive: compose
canonical topologies (USB-C power with 5.1k CC pulldowns; 555 astable; 100nF
decoupling per power pin) and compute values from datasheet formulas,
writing the formula beside the value.

## The call

    from tuicad.build import build_board

    build_board(
        intent_text,          # the confirmed brief
        planner,              # object with plan(intent) -> design ops
        write_schematic,      # per board class (no schematic API exists)
        name="my-board",
        approval=<token>,     # from tuicad.fab.approval, or
        auto_approve=True,    # operator-driven runs only
    )

Launchers for the shipped 555-flasher class (any OS):

    # Windows
    tuicad.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in" --auto-approve
    # macOS / Linux (python3 must import pcbnew; else set KICAD_PYTHON)
    ./tuicad.sh "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in" --auto-approve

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
untouched. Footprint and symbol libraries are found per-OS (see above);
never hardcode an install directory in code you emit.

## The gates (the product)

1. DRC: `kicad-cli pcb drc --format json --severity-all --schematic-parity` -
   canExport only when violations, unconnected, and parity are all empty.
   Parsing fails closed.
2. Approval: HMAC-signed token bound to the exact design (board + schematic
   bytes), issued by `python -m tuicad.fab.approval <board> --schematic <sch>`
   with `tuicad_APPROVAL_SECRET` set in the user-facing environment, or
   auto_approve for operator-driven runs.

Nothing is written to disk without both. Each violation carries net names,
item type, and position - diagnose from positions. Dump real pad geometry
before hand-routing (FootprintLoad + .Pads(): numbers, positions, SMD vs
THT; THT pads connect on all layers, SMD needs a via to reach back copper).
Parity gotchas: schematic Footprint must be "Lib:Name" (bare name never
matches); derive in_bom from the library symbol; map every pin including SH
and control pins.

## Shipped artifacts

    PCB STORAGE ROOM/<name>-<timestamp>/
      spec.md  design/<name>.kicad_pcb .kicad_sch .kicad_pro
      fab/     Gerbers (F_Cu, B_Cu, Edge_Cuts...) .drl bom.csv pnp.csv
      3d/      <name>.glb <name>.step   report.md

Gerbers must include F_Cu.gtl, B_Cu.gbl, Edge_Cuts.gm1 and drill starting
with the Excellon M48 magic. Match artifact names by SUFFIX - board names
may contain hyphens. 3D: `kicad-cli pcb export glb|step`; raytraced render
is the GUI step.

## Use subagents to ship faster

Dispatch independent work in parallel; keep your own context for
coordination. Good dispatches:

- **Spec review** - one subagent audits the spec (rails, current budget,
  schematic/BOM parity) while you draft ops.
- **Fan-out boards** - one agent per board class when a job spans several
  boards; each gets the full brief and its own output dir.
- **DRC triage** - one agent diagnoses a failing DRC report (positions +
  net names) while you route or fix elsewhere.
- **Fresh-eyes review** - a subagent re-reads the finished build against
  the spec before approval; it did not write the code, so it sees what you
  can't.

Rules:

- Never two implementers on the same files - one writer per file set.
- Every subagent gets a self-contained brief: paths, acceptance criteria,
  and the exact command to verify.
- Verify subagent output yourself before trusting it - run the DRC gate,
  don't read the report and nod.
- Size the dispatch to the work: don't fan out for a 30-line fix.

## Scope and honesty

- 2-layer boards are the proven scope; HDIs and high-speed constraints are
  out of scope today.
- State which design path produced a build: the shipped flasher class is
  script-specified (it proves the machinery, not AI design); when you write
  the ops from the user's description, that is the AI designing. Say which
  ran.
- After any successful build, tell the user to open the board in pcbnew and
  review it before ordering: the gates catch DRC, not engineering judgment.