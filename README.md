![TUICAD](docs/assets/banner.svg)

[![tests](https://img.shields.io/badge/tests-53%20passing-brightgreen)](MANUAL.md)
[![kicad](https://img.shields.io/badge/KiCad-10-4b48d6)](MANUAL.md)
[![python](https://img.shields.io/badge/python-3.11%2B-blue)](MANUAL.md)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

# TUICAD

**TUICAD connects your terminal AI to the real KiCad toolchain — so the AI that chats with you is the one that designs the board.**

You describe the board you want to create then, your agent (Claude Code, Codex, any  CLI Based AI with the `/tuicad` skill) designs the circuit — topology, parts, values, placement, routing — and drives TUICAD, which builds the design in KiCad, gates it (DRC + your signed approval), and files a fab-ready package: Gerbers, drill, BOM, pick-and-place, 3D models.


## Who this is for?

- **Makers and engineers** who want their AI BASED CLI to produce a Good, DRC-clean, orderable board.
- **Agent builders** who want a working reference for driving KiCad (`pcbnew`, `kicad-cli`) from an agent.
- **Not (yet)** for high-speed/HDI designs.

## Quick start

Requirements: [KiCad 10](https://www.kicad.org/download/) (tested on Windows), Python 3.11+.

```bat
git clone https://github.com/WhitneyTheByteWiz/tuicad.git
cd tuicad
tuicad.cmd "USB-powered 555-timer LED flasher,ets..."
```

That runs the shipped 555-flasher class and needs nothing else. To build *your* board, open this repo in your terminal AI (with the `/tuicad` skill installed — see [MANUAL.md](MANUAL.md)) and ask it to design it; it writes the design ops, drives the pipeline, and iterates until DRC is clean.

> Approval: every build stops at a signed-approval gate before fab export. The gate is enforced by the pipeline, not by politeness. `--auto-approve` is for runs you are driving yourself.

## What you get

```
PCB STORAGE ROOM/<name>-<timestamp>/
  design/  <name>.kicad_pcb  .kicad_sch  .kicad_pro   (opens in KiCad)
  fab/     F_Cu B_Cu Edge_Cuts .drl bom.csv pnp.csv   (zip this for JLCPCB/PCBWay)
  3d/      <name>.glb <name>.step                     (3D viewer)
  spec.md  report.md                                  (what ran, what it scored)
```

##

![how it works](docs/assets/demo.svg)

The agent's design decisions are validated atomically before anything touches the board; invalid ops change nothing. If DRC fails, the agent reads the report and fixes the design — that loop is the skill's job.

## Honest status

- Tested on Windows + KiCad 10. macOS/Linux paths exist but are untested.
- Simple 2-layer boards today; the flasher class is the proven end-to-end path.
- AI-designed boards need human review before ordering — the gates catch DRC, not bad engineering judgment.
- The 555-flasher demo is script-specified: it proves the machinery, not AI design. When your agent writes the ops, that *is* the AI designing.

## Read more

- [MANUAL.md](MANUAL.md) — operator manual: build, review, order, extend
- [SKILL.md](.opencode/skills/tuicad/SKILL.md) — the KiCad automation playbook your agent loads
- [docs/superpowers/specs/2026-12-04-tuicad-design.md](docs/superpowers/specs/2026-12-04-tuicad-design.md) — original design spec

## License

[MIT](LICENSE)
