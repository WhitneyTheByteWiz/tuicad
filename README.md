![AI KiCad Agent](docs/assets/banner.svg)

[![tests](https://img.shields.io/badge/tests-68%20passing-brightgreen)](MANUAL.md)
[![kicad](https://img.shields.io/badge/KiCad-10-4b48d6)](MANUAL.md)
[![python](https://img.shields.io/badge/python-3.11%2B-blue)](MANUAL.md)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

# AI KiCad Agent

Describe a board. Get a manufacturable PCB.

```
ai-kicad-build.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in" --planner llm --auto-approve
```

One command takes a board description all the way to production files: the
circuit is designed, the schematic is drawn, the board is routed in real
KiCad, a fail-closed DRC check must pass behind your signed approval, and
Gerbers, drill, BOM, pick-and-place and 3D models are filed in an organized
folder.

![how it works](docs/assets/demo.svg)

## In plain terms

1. **You describe** what the board should do.
2. **The agent designs it** - circuit, schematic, placement, routing -
   running the real KiCad toolchain (`pcbnew`, `kicad-cli`), not a
   simulator.
3. **Two gates must pass** before anything ships: DRC (0 violations, 0
   unconnected, 0 schematic-parity issues) and your approval, which is
   signed and bound to that exact design.
4. **You get files a fab accepts** - zip `fab/` for JLCPCB/Pcbway - plus
   the 3D model and the editable KiCad project for the next revision.

## What lands on disk

```
PCB STORAGE ROOM/flasher-20261207-203036/
  design/  flasher.kicad_pcb .kicad_sch .kicad_pro    (pcbnew / eeschema)
  fab/     F_Cu B_Cu Edge_Cuts .drl bom.csv pnp.csv  (send to JLCPCB)
  3d/      flasher.glb flasher.step                   (3D viewer, raytraced)
  spec.md  report.md                                  (what ran, what it scored)
```

## Two modes

| Mode | Command | Meaning |
|---|---|---|
| LLM | `--planner llm` | the AI designs any board you describe |
| Class | *(default)* | the proven 555-flasher board class, no API key needed |

## Under the hood

A design-op schema validated atomically before anything mutates a board.
DRC as a real `kicad-cli` gate. Fab export gated on an HMAC-signed approval
bound to the exact design. A plan-DRC-repair loop that feeds violations
back until the board is clean. 68 tests, deterministic drivers, no network
needed for CI.

## Read more

- [MANUAL.md](MANUAL.md) - the operator manual: build, review, order, extend
- [.opencode/skills/ai-kicad-agent/SKILL.md](.opencode/skills/ai-kicad-agent/SKILL.md) - the KiCad automation playbook for agents
- [docs/superpowers/specs/2026-12-04-ai-kicad-agent-design.md](docs/superpowers/specs/2026-12-04-ai-kicad-agent-design.md) - the original design spec

## License

[MIT](LICENSE)
