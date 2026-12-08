![TUICAD](docs/assets/banner.svg)

[![tests](https://img.shields.io/badge/tests-53%20passing-brightgreen)](MANUAL.md)
[![kicad](https://img.shields.io/badge/KiCad-10-4b48d6)](MANUAL.md)
[![python](https://img.shields.io/badge/python-3.11%2B-blue)](MANUAL.md)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

# TUICAD

Your terminal agent designs it. Real KiCad builds it.

TUICAD connects your CLI-based AI (Claude Code, Codex, any agent loading the `tuicad` skill) to the real KiCad toolchain. You describe a board in plain English; your agent decides the circuit — topology, parts, values, placement, routing — and drives TUICAD, which builds the design in KiCad, gates it behind DRC and your signed approval, and files a fab-ready package: Gerbers, drill, BOM, pick-and-place, 3D models.

There is no hosted LLM and no API key inside TUICAD. The intelligence is your agent; TUICAD is the hands and the gates.

## Who this is for

| | |
|---|---|
| **PCB makers & engineers** | Want their terminal AI to produce a real, DRC-clean, orderable board — not a chat answer about one. |
| **Agent builders** | Want a working reference for driving KiCad (`pcbnew`, `kicad-cli`) from an agent. |
| **Not (yet)** | High-speed / HDI designs. TUICAD targets simple 2-layer boards today. |

## Quick start

Requirements: KiCad 10 (tested on Windows), Python 3.11+.

```bat
git clone https://github.com/WhitneyTheByteWiz/tuicad.git
cd tuicad
tuicad.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in"
```

That runs the shipped 555-flasher class — no API key, no latency. To build *your* board, open this repo in your terminal AI (with the `tuicad` skill installed — see [MANUAL.md](MANUAL.md)) and ask it to design it. Your agent writes the design ops, drives the pipeline, and iterates until DRC is clean.

> **Approval gate.** Every build stops at a signed-approval token before fab export. `--auto-approve` is for runs you are driving yourself; the gate is enforced by the pipeline, not by politeness.

## Two paths

| Path | Command | What happens |
|---|---|---|
| See the pipeline | `tuicad.cmd "..." --auto-approve` | Builds the proven 555-flasher class; DRC runs; fab package files after your approval. |
| Build your board | Ask your terminal AI | Your agent writes ops, drives `pcbnew` + `kicad-cli`, fixes DRC failures, stops for approval before anything ships. |

## How it works

1. **You describe** the board — rails, interfaces, loads, constraints, fab target.
2. **Your agent designs** — design ops (outline, nets, components, tracks, vias) validated atomically before anything touches the board.
3. **KiCad builds** — real pcbnew project + schematic; headless `kicad-cli` DRC gate.
4. **You approve** — HMAC-signed token bound to the exact board + schematic bytes.
5. **You get** — fab folder, 3D models, spec and report, filed in `PCB STORAGE ROOM/`.

![how it works](docs/assets/demo.svg)

## What you get

```
PCB STORAGE ROOM/<name>-<timestamp>/
  design/  <name>.kicad_pcb  .kicad_sch  .kicad_pro   (opens in KiCad)
  fab/     F_Cu.gtl  B_Cu.gbl  Edge_Cuts.gm1  .drl  bom.csv  pnp.csv   (zip for JLCPCB/PCBWay)
  3d/      <name>.glb  <name>.step   (3D viewer)
  spec.md  report.md                                (what ran, what it scored)
```

Gerbers must include `F_Cu.gtl`, `B_Cu.gbl`, `Edge_Cuts.gm1`; drill starts with Excellon `M48` magic. Match artifacts by suffix — board names may contain hyphens.

## Honest status

<details>
<summary>Read before ordering</summary>

- **Tested on Windows + KiCad 10.** macOS/Linux paths exist but are untested — probe `kicad-cli` and `pcbnew` before your first build.
- **Simple 2-layer boards** are the proven scope. High-speed / HDI is out of scope today.
- **AI-designed boards need human review.** The gates catch DRC violations, not bad engineering judgment.
- **The flasher class is script-specified** — it proves the machinery, not AI design. When your agent writes the ops, that *is* the AI designing.

</details>

## Install the skill in your agent

The `tuicad` skill teaches any terminal agent how to drive this pipeline:

- [`.opencode/skills/tuicad/SKILL.md`](.opencode/skills/tuicad/SKILL.md) — the KiCad automation playbook (per-OS environment resolution, intent elicitation, subagent dispatch, gates, honesty)

## Read more

- [MANUAL.md](MANUAL.md) — operator manual: build, review, order, extend
- [docs/superpowers/specs/2026-12-04-tuicad-design.md](docs/superpowers/specs/2026-12-04-tuicad-design.md) — original design spec

## License

[MIT](LICENSE)
