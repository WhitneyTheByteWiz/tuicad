---
name: ai-kicad-agent
description: >-
  Automate PCB design in KiCad from an AI agent - drive KiCad's scripting API
  and CLI to take a plain-English board description to a production-ready PCB
  (design ops -> real pcbnew project -> schematic -> DRC gate -> user approval ->
  Gerbers/Excellon/BOM/pick-and-place). Use this whenever the user wants to
  programmatically create, route, check, or export a PCB with KiCad - mentions
  kicad-cli, pcbnew, .kicad_pcb, .kicad_sch, Gerbers, DRC, "AI designed board",
  "agent designs circuits", or asks to automate any part of schematic capture,
  footprint placement, routing, DRC repair, or fab export. Also the right skill
  when debugging existing KiCad automation code that hits DRC violations,
  schematic-parity mismatches, or shorting tracks.
---

# AI KiCad agent: driving KiCad programmatically end-to-end

This skill captures what actually works for agent-driven PCB design on a
Windows host with KiCad 10.x, verified against a real build (55-test suite,
DRC-clean acceptance board, exported fab artifacts). It exists because KiCad's
automation surface has several sharp edges that cost hours to discover, and
because an LLM designing boards needs a validated-ops substrate, not raw API
calls.

A complete working reference implementation lives at:

    the repo root

Read it before writing new code - `src/ai_kicad/` (ops, apply, drc, fab,
agent loop) and `tests/ai_kicad/acceptance/test_end_to_end.py` (the full
pipeline harness with a deterministic planner standing in for the LLM).

## 1. Environment discovery (do this first, every time)

- KiCad version is NOT guaranteed: check installed versions under
  `C:\Program Files\KiCad\<version>\`. Pick the newest.
- `pcbnew` imports ONLY under KiCad's bundled interpreter. On this host:
  `C:\Program Files\KiCad\10.0\bin\python.exe`. System Python cannot import
  pcbnew - tests that need pcbnew must self-skip under system Python.
- `kicad-cli` lives in the same `bin\` and is the headless interface for DRC
  and fab export (`kicad-cli pcb drc --format json`, `kicad-cli pcb export
  gerbers|drill|pos`, `kicad-cli sch export bom`).
- Verify the install with a probe before building on it: create a minimal
  board, run DRC, export one Gerber set. Ten minutes of probing saves a day.

## 2. The API reality (hard-won; do not re-discover)

| Expectation | Reality on KiCad 10 | Consequence for the agent |
|---|---|---|
| Schematic scripting | **No schematic Python API.** `pcbnew` is PCB-only | Author `.kicad_sch` as S-expression text (symbol blocks lifted from `share/kicad/symbols`, net labels placed at pin coordinates). Verified: KiCad reads it, netlist/BOM export works. |
| Netlist import | **No PCB netlist-import API** | Build nets directly (`NETINFO_ITEM` + `PAD.SetNet`). Net names must match the schematic exactly or `--schematic-parity` flags every mismatch. |
| Autorouter | **No scriptable autorouter** | Routing is computed by the agent and emitted as `PCB_TRACK`/`PCB_VIA` ops. Fine for simple 2-layer boards; treat as an algorithm you own. |
| DRC / fab export | **CLI capabilities, not `pcbnew`** | `kicad-cli ... --format json` is the machine-readable gate. GUI DRC is not available headlessly. |
| Approval gate | **Cannot be enforced by KiCad** | If "user must approve before fab export" matters, enforce it in the agent layer - `kicad-cli` exports whenever asked. |

## 3. The pipeline that works

    intent -> design ops (validated atomically) -> apply to pcbnew project
      -> project.save() -> write .kicad_sch S-expressions with matching net labels
      -> run_drc (kicad-cli, --schematic-parity) -> canExport veto
      -> user approval (signed token, bound to design digest)
      -> export_fab (gerbers, drill, pos, bom)

Design ops: pure data (dataclasses - SetBoardOutline, AddNet, PlaceComponent,
AddTrack, AddVia), each self-validating; `apply_ops` validates the WHOLE plan
before dispatching anything (an invalid plan must leave the project
untouched), including plan-order net references (a track referencing a net
only declared later is a validation error, not a mid-apply crash).

Planner is the decision-maker: a `DesignPlanner` protocol that receives only
the intent and returns ops. Production fills it with an LLM; tests substitute
a deterministic planner. The loop itself never makes design decisions.

## 3.5 Translating user requirements into a design spec

"Make a PCB for X" is not a design brief. Before any ops are generated, turn
the request into a structured spec the planner can consume. The spec is the
contract between the human's intent and the agent's design decisions - a
wrong assumption is cheap to catch in spec review and expensive to catch in
DRC.

**Design spec template** (fill what is given, flag what is assumed):

    Board class: (e.g. USB-powered flasher, sensor node, motor driver)
    Functional blocks: each block with its job ("555 astable oscillator
        driving 4 LEDs", "USB-C power input with 5.1k CC pulldowns")
    Power tree: source -> rails (voltage, current budget per rail)
    Interfaces: connectors and what is on the other end (USB-C host, header
        pins, battery, antenna)
    Constraints: layers, board size, mounting holes, enclosure, environment
    Part preferences: through-hole vs SMD, specific families if demanded
    Fab target: JLCPCB/Pcbway-class capabilities (min track/space, via sizes)

**Elicit before designing when the brief is ambiguous** - each answer below
changes the netlist, not just the documentation:

- Power: source (USB 5V? battery? PoE?), rails needed, current per rail
- Interfaces: which connector, what plugs into it, any protocol
  (UART/I2C/SPI/CAN), header pin counts
- Compute/radio: MCU family or "just logic", any wireless (BLE/WiFi/LoRa),
  antenna keep-out areas
- Physical: board size, mounting hole positions/count, enclosure constraints
- Layers: 2-layer is the v1 sweet spot; 4+ only with a real reason
- Environment: indoor/industrial temperature, conformal coating needs
- Volume/cost: prototype (fewer unique parts, looser tolerances) vs
  production (DFM, cheaper alternates)

**Decompose into canonical topologies.** PCB design is largely composition of
known-good circuits; the agent's judgment is choosing which ones and sizing
them, not inventing new ones. Keep a shelf:

- USB-C power input: VBUS/GND + 5.1k CC pulldowns on CC1/CC2
- 555 astable: R1 (charge) / R2 (discharge) / C1 timing, output pin 3,
  control pin 5 bypassed to GND, discharge pin 7
- LED channel: driver output -> series resistor -> LED -> GND;
  R = (Vrail - Vled) / Iled
- Level shifting, RC filters, reset RC, ESD diodes on external pins
- Decoupling: 100nF per power pin, bulk cap per rail entry

Where a datasheet formula sizes a value (timing RC, divider, series resistor),
compute it from the stated requirement and record the formula next to the
value in the spec, so a reviewer can re-check the arithmetic.

**Honesty:** today each board class ships with its translation coded in a
deterministic planner (see the acceptance test's Stub555Planner); the LLM
planner that owns this step for arbitrary briefs is the intended next
component. Until it exists, say the spec was authored per board class, not
decided by an AI.

## 4. The DRC-repair loop (where the real work is)

Route once, then iterate against live JSON - never guess:

1. Run the pipeline to the DRC step and capture the report:
   `kicad-cli pcb drc --format json --severity-all --schematic-parity
   --exit-code-violations -o report.json board.kicad_pcb`
   (exit code 5 means "violations found" - read the JSON, don't treat it as a
   crash; other non-zero exits are real failures.)
2. Every violation carries `items[]` with net names, item type
   (track/pad/via), and a position. Diagnose from the positions, not vibes.
3. Dump real pad geometry before hand-routing:
   `pcbnew.FootprintLoad(<lib.pretty>, <name>)` then iterate `.Pads()` -
   numbers, positions, and SMD-vs-THT attribute (THT pads connect on all
   layers; SMD pads need a via to reach the back copper).
4. Fix and re-run. A converged 2-layer route of a ~15-part board took ~10
   iterations. That's normal.

Common violations and their fixes:

- **Tracks crossing / shorting:** two same-layer nets crossing with no via.
  Either reroute, or move one net to the other layer with vias at both
  transition points. Vias at SMD pads are accepted by DRC.
- **Crossing your own part's pads** (e.g. a track running over an adjacent
  pin's pad - DIP pin columns are ~2.54 mm apart): approach pins from a
  direction where the neighboring pad doesn't sit, and remember a horizontal
  bus between two pads still crosses the pad pocket.
- **Clearance violations near pads:** DRC clearance is edge-to-edge (track
  half-widths count). ~0.45 mm center-to-center is the practical floor;
  squeeze routes between adjacent DIP pins only at the midpoint gap.
- **When F.Cu is walled in:** walls come from tall verticals (e.g. a VCC
  column) and horizontal buses. Cross the wall on B.Cu - but check B.Cu's own
  occupants first (ground trunks, layer drops) for the same crossings.
- **`unconnected_items` on a single-pad net:** a net with one pad (e.g. an
  unused pin) still needs at least one track touching its pad.
- **Solder-mask bridges** accompany most shorts - fix the short, they go.

### Schematic-parity gotchas (all silent until DRC)

- The schematic's `Footprint` property must be `Library:Name` - the bare
  footprint name will never match the board's FPID (17 parity hits on a
  17-part board).
- Derive `(in_bom ...)` from the library symbol's own flag instead of
  hardcoding (Mechanical symbols like MountingHole declare `in_bom no`).
- Map EVERY symbol pin in the schematic, including ones with no PCB partner
  (USB-C `SH` shield pins, NE555D pin 5 CONTROL). Unmapped pins become
  `unconnected-(...)` pseudo-nets on the PCB side.

## 5. The gates (keep them; they're the product)

- **DRC veto:** `canExport` returns True only when violations, unconnected
  items, AND schematic-parity sections are all empty. Parse fail-closed: a
  report missing the `violations` key is an error, not a pass.
- **Approval:** an HMAC-signed token carrying design digest + schematic path
  + nonce + expiry. Issued only by the user-facing layer
  (`python -m ai_kicad.fab.approval <project>`); the export module must not
  be able to mint tokens (there's a test asserting exactly that). Verify
  order in `export_fab`: `verify_approval` -> DRC run/veto -> only then any
  CLI invocation or output directory creation.
- **Known residual:** the signing secret is readable in-process, so the
  "agent can't self-approve" guarantee rests on the secret living outside the
  agent's tool surface. Disclose this to users; harden before multi-user.

## 6. Running and testing on this setup

- No pytest on the host - use `unittest`. Run the suite under KiCad's
  bundled Python from the repo root:
  `& "C:\Program Files\KiCad\10.0\bin\python.exe" -m unittest discover -s tests -t .`
- `-t .` matters: with `-s tests` alone, `tests/ai_kicad` shadows `src/ai_kicad`
  and every import fails.
- For scratch experiments (dumping DRC JSON, pad tables), load the acceptance
  module by file path with `importlib` (register it in `sys.modules` first so
  dataclass processing works) instead of moving files around.
- Expected noise: "Adding duplicate image handler..." lines from wx on pcbnew
  import. The suite is green when `OK` prints.

## 8. Every build ships the full KiCad surface

A build is not done until all of it exists, and all of it comes from KiCad
itself:

- Schematic - .kicad_sch (opens in eeschema)
- Board - .kicad_pcb (opens in pcbnew; reload through pcbnew.LoadBoard in
  tests rather than trusting in-memory state)
- Fab package - kicad-cli pcb export gerbers / drill / pos, sch export bom.
  Verified, not just globbed: the Gerber set must include F_Cu.gtl,
  B_Cu.gbl and Edge_Cuts.gm1 (a bare .gbrjob is bookkeeping, not a plot),
  and the drill file must start with the Excellon M48 magic.
- 3D - kicad-cli pcb export glb (and step for MCAD). The GLB is what the
  KiCad 3D viewer displays; raytraced renders show whatever 3D models the
  footprints carry, so library footprints with models render properly and
  custom footprints must declare one or they render as placeholders.
  Raytracing itself is a GUI step (pcbnew View 3D Viewer raytrace); headless
  you can prove the 3D data exists via the GLB and STEP exports, but render
  quality is verified by eye.

File every build in the PCB STORAGE ROOM - one organized directory per
build, self-describing enough that a later session can review, order, and
re-open it without guessing:

    PCB STORAGE ROOM/<board-name>-<timestamp>/
        spec.md                     the design spec the build ran from
        design/<name>.kicad_pcb     the routed board
        design/<name>.kicad_sch     the schematic
        design/<name>.kicad_pro     the KiCad project file
        fab/                        Gerbers, Excellon drill, BOM, pick-and-place
        3d/<name>.glb               the 3D model (3D viewer / raytracing)
        3d/<name>.step              the MCAD exchange model
        report.md                   DRC counts, artifacts, how to order

One call does the whole thing (reference implementation:
src/ai_kicad/build.py):

    build_board(intent, planner, write_schematic, name=..., auto_approve=...)

From the repo root, use the launcher (it handles the bundled-Python path
quirk and the missing-key message):

    ai-kicad-build.cmd "<intent>" --name <name> --auto-approve
    ai-kicad-build.cmd "<intent>" --planner llm --auto-approve

Under the hood that is the bundled Python with src injected (its launcher
ignores PYTHONPATH, which is why the launcher exists):

    python -c "import sys; sys.path.insert(0,'src'); import runpy;
      runpy.run_module('ai_kicad.build', run_name='__main__')" \
      "<intent>" --name <name> --auto-approve

Board names may contain hyphens; every completeness and artifact check
must match on file-name SUFFIX, because splitting on the first hyphen
misreads layers in names like launcher-ok-F_Cu.gtl (this shipped as a bug
and has a regression test).

The fab export inside a build stays approval-gated: pass a token from the
user-facing layer, or use --auto-approve only for runs the operator is
driving themselves with the approval secret provisioned.

## 9. The LLM planner and the repair loop (any board)

The planner protocol is where the AI actually designs. A production planner
(src/ai_kicad/agent/llm.py) sends the intent to an OpenAI-compatible chat
API and answers with design-ops JSON; src/ai_kicad/agent/repair.py runs the
agentic cycle:

    plan -> apply (atomic validation) -> kicad-cli DRC
        -> findings fed back verbatim -> re-plan -> ... -> clean

It stops at the first clean design and fails loudly at the round cap
(default 5) rather than shipping something dirty. The network call is a
plain complete(messages) -> str function, so tests substitute a
deterministic driver and no key is needed for CI.

What the live endpoint taught (each of these cost a timed-out run):

- A long system prompt stalls reasoning models on NVIDIA free tier for
  minutes; a bare JSON ask answers instantly. Keep the system prompt to
  the ops schema plus core rules.
- Cap max_tokens (8192) and the read timeout (180s). Uncapped, a
  rambling model hangs the loop.
- Models speak dialects: op keys action/operation/kind/type, field
  aliases, code fences, prose around the JSON. Normalize all of them and
  name the offending entry on anything still unknown.
- The endpoint 504s and DNS-fails intermittently, so the planner falls
  back through the effort chain instead of failing the build.

Driver selection (ai-kicad-build.cmd ... --planner llm):
- NVIDIA: reads NVIDIA_API_KEY from the environment, model from
  NVIDIA_MODEL (default stepfun-ai/step-5-preview), endpoint
  https://integrate.api.nvidia.com/v1. The key must be visible to the
  process - a harness-served session credential is not.
- Other providers: write another driver returning the same complete()
  function.

Until a planner is wired for a board class, that class does not exist yet:
state which planner produced the build (deterministic class vs LLM) instead
of implying the AI designed something a script specified.

## 10. State honestly what is and isn't automated

A faithful agent of this kind currently ships: the substrate (ops, gates,
export, DRC repair loop) and any deterministic planner you hand it. The
LLM-decides-everything step is a planner implementation away - a tool-use
loop (LLM proposes ops -> schema validation applies -> DRC feedback ->
repair). Don't describe a deterministic-planner run as "the AI designed it" -
say the machinery ran the design a script specified.
