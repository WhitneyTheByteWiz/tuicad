# Design: AI KiCad Agent

Date: 2026-12-04
Topic: AI KiCad Agent
Status: Draft — awaiting approval

## Intent

Build an AI agent that automates printed circuit board (PCB) design inside KiCad. A user describes a board in everyday description ("USB-powered 555-timer LED flasher, 4 LEDs, USB-C in, two mounting holes"); the agent produces the schematic, netlist, component placement, routing, and a DRC-clean design; the user reviews and approves; production-ready fab files (Gerbers, Excellon drill, BOM, pick-and-place) are exported.

Autonomy decision (user-confirmed): the agent autonomously decides the circuit design — topology, component selection, values, placement strategy — from the user's board description of what they want. The user states intent; the agent executes the design end-to-end; the user reviews and approves the final result before fab export. The user does not hand-author the circuit.

## The why

The gap between "I have an idea for a circuit" and "I have files I can send to a fab" currently costs a human engineer days of specialized labor (schematic capture, footprint hunting, placement, routing, DRC, export) and hundreds of dollars of expert time. KiCad is powerful but assumes expertise. The AI closes the gap: describe → agent builds → review → fab.

## Goals

- G1: Given a board description of a desired board, autonomously produce a manufacturable design.
- G2: Output must be a real KiCad project (native files) the user can open in the KiCad GUI and iterate on.
- G3: Design must pass DRC before fab export.
- G4: Export fab-ready artifacts: Gerbers, Excellon drill, BOM, pick-and-place.
- G5: Human-in-the-loop approval gate before anything is sent to a fab.

## Non-goals (v1)

- Advanced routing: high-speed, differential pairs, 4+ layers.
- Complex analog / multi-stage power design authoring.
- Team / collaboration features (pro tier later).

## Anti-goals

- A DRC-clean or fab-file-correct board that doesn't actually work counts as failure.

## Constraints

- Execution substrate: KiCad's Python scripting API (KiCad 7+; KiCad 8 has a newer API surface).
- KiCad version on host: installed (exact version TBD).
- Host platform: Windows.
- LLM backend: TBD.

## Approaches considered

- **Option 1 — Agent draws inside KiCad (CHOSEN).** The agent drives KiCad's own tooling via its Python API, producing a native KiCad project. DRC and fab export reuse mature KiCad code. Human review = open in KiCad GUI.
- **Option 2 — Own AI design engine.** Agent owns placement/routing/DRC computation, emits fab files itself. Rejected for v1: scope.

- **Option 3 — Orchestrator.** LLM decides, tools execute (KiCad API + autorouter + DRC + export). Viable; folded conceptually into Option 1's substrate choice.

## Decisions

- The agent will operate through KiCad's Python scripting API on a real KiCad project — Option 1.
- Autonomy: agent autonomously decides all circuit design content from the user's board intent; user approves final design before fab export.
- Human approval gate before fab export (covers final design + DRC + fab files).
- v1 target board class: simple 2-layer boards with basic components (validated by the "555 LED flasher" acceptance board); more complex board classes (e.g., drone) are future iterations.

## What's left to the builder

1. Spike: verify KiCad Python API capabilities on the installed version for schematic creation, placement, routing, DRC, export.
2. Pin down exact KiCad version + API surface.
3. Implement agent design loop (prompt → design ops → DRC check → export).
4. Run v1 acceptance test: end-to-end AI design of the 555 LED flasher board.

## Open questions

- ~~Who decides the circuit topology — the agent or the user?~~ **RESOLVED (2026-12-04, user-confirmed):** the agent decides everything. The user just describes what they want to build; the agent does everything through to final PCB + Gerber files. (User's example framing: "make a PCB for a drone" → agent designs it.)
- ~~What terminates the autonomous design phase...~~ (partially addressed by autonomy decision: final design + DRC + user approval before export is the terminal gate.)
- Exact KiCad version and Python API maturity.
- LLM provider / model access.
