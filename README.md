![TUICAD](docs/assets/banner.svg)

[![tests](https://img.shields.io/badge/tests-53%20passing-brightgreen)](MANUAL.md)
[![kicad](https://img.shields.io/badge/KiCad-10-4b48d6)](MANUAL.md)
[![python](https://img.shields.io/badge/python-3.11%2B-blue)](MANUAL.md)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

# TUICAD

**Describe a board. Get a manufacturable PCB.**

TUICAD is an AI agent that drives the real [KiCad](https://www.kicad.org/) toolchain end to end: it designs the circuit, draws the schematic, places and routes the board, checks it with a fail-closed DRC gate, and exports fab-ready Gerbers, drill files, BOM, pick-and-place and 3D models.

```
tuicad.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in"
```

One command, one folder of files a fab house accepts.

## Who this is for

- **Makers and engineers** who want a working, DRC-clean board from an English description — not a simulator, not a chat answer, actual KiCad files.
- **Agent builders** who want a reference for driving KiCad (`pcbnew`, `kicad-cli`) from an AI agent.
- **Not (yet)** for high-speed/HDI designs: TUICAD targets simple 2-layer boards today.

## Quick start

Requirements: [KiCad 10](https://www.kicad.org/download/) (tested on Windows), Python 3.11+.

```bat
git clone https://github.com/WhitneyTheByteWiz/tuicad.git
cd tuicad
tuicad.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in"
```

The default run builds the proven 555-flasher class and needs **no API key**. For arbitrary board descriptions, set `NVIDIA_API_KEY` and pass `--planner llm`:

```bat
setx NVIDIA_API_KEY your-key
tuicad.cmd "ESP32 sensor hub, I2C temperature + OLED, USB-C power" --planner llm --auto-approve
```

> Approval: by default every build stops at a signed-approval gate before fab export. `--auto-approve` is for operator-driven runs only. Nothing reaches the output folder without both gates passing.

## What you get

```
PCB STORAGE ROOM/<name>-<timestamp>/
  design/  <name>.kicad_pcb  .kicad_sch  .kicad_pro   (opens in KiCad)
  fab/     F_Cu B_Cu Edge_Cuts .drl bom.csv pnp.csv   (zip this for JLCPCB/PCBWay)
  3d/      <name>.glb <name>.step                     (3D viewer)
  spec.md  report.md                                  (what ran, what it scored)
```

## How it works

1. **You describe** the board in plain English.
2. **The agent designs it** — circuit, schematic, placement, routing — driving the real KiCad binaries, not a model of them.
3. **Two gates**: (1) `kicad-cli` DRC must report 0 violations / 0 unconnected / 0 schematic-parity issues; (2) your approval, HMAC-signed and bound to that exact design.
4. **You get** fab-ready files plus the editable KiCad project for the next revision.

![how it works](docs/assets/demo.svg)

Design decisions are made by the planner (LLM or deterministic class); the pipeline only executes, validates, and gates. If the design ops are invalid, nothing touches the board. If DRC fails, the loop feeds violations back and retries.

## Honest status

- Tested on Windows + KiCad 10. macOS/Linux paths exist but are untested.
- Simple 2-layer boards today; the flasher class is the proven end-to-end path.
- LLM-designed boards need human review before ordering — the gates catch DRC, not bad engineering judgment.
- The 555-flasher demo is script-specified: it proves the machinery, not AI design. With `--planner llm`, the AI is doing the designing.

## Read more

- [MANUAL.md](MANUAL.md) — operator manual: build, review, order, extend
- [.opencode/skills/tuicad/SKILL.md](.opencode/skills/tuicad/SKILL.md) — the KiCad automation playbook for agents (works with TUICAD itself)
- [docs/superpowers/specs/2026-12-04-tuicad-design.md](docs/superpowers/specs/2026-12-04-tuicad-design.md) — original design spec

## License

[MIT](LICENSE)
