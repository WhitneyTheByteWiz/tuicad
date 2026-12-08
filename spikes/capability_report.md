# KiCad Python API capability report

- Generated: 2026-12-04 20:23:17
- Probe runtime: 8.3s
- Result: **8/8 capabilities passed**
- Probe script: `spikes/kicad_api_probe.py`
- Fixture workspace: `spikes/probe_workspace/`

## Summary

| Capability | Status | Evidence |
|---|---|---|
| environment | PASS | KiCad 10.0.6 with bundled Python 3.11.5 |
| project_creation | PASS | Created .kicad_pro (valid JSON, accepted by kicad-cli during DRC) |
| schematic_creation | PASS | Authored .kicad_sch by S-expression; KiCad exported netlist and BOM |
| pcb_creation | PASS | Created and reloaded a 2-layer .kicad_pcb with a 40x30 mm board outline |
| component_placement | PASS | Placed 3 library footprints; reference/value/position/pad-net survive save+reload |
| routing | PASS | Routed all 3 nets on 2 layers (6 tracks + 1 via); connectivity reports 0 unconnected |
| drc | PASS | Headless DRC via kicad-cli returns machine-readable JSON; fixture is clean (0 violations, 0 unconnected, 0 schematic-parity issues) |
| fab_export | PASS | Exported all four fab artifact types: Gerbers, Excellon drill, BOM, pick-and-place |

## Details

### environment — PASS

KiCad 10.0.6 with bundled Python 3.11.5

```json
{
  "python": "3.11.5",
  "python_executable": "C:\\Program Files\\KiCad\\10.0\\bin\\python.exe",
  "pcbnew_version": "10.0.6",
  "kicad_bin": "C:\\Program Files\\KiCad\\10.0\\bin",
  "kicad_cli": "C:\\Program Files\\KiCad\\10.0\\bin\\kicad-cli.exe",
  "cli_version": "10.0.6",
  "symbol_lib": "C:\\Program Files\\KiCad\\10.0\\share\\kicad\\symbols",
  "footprint_lib": "C:\\Program Files\\KiCad\\10.0\\share\\kicad\\footprints"
}
```

### project_creation — PASS

Created .kicad_pro (valid JSON, accepted by kicad-cli during DRC)

```json
{
  "path": "spikes\\probe_workspace\\probe.kicad_pro",
  "bytes": 247,
  "keys": [
    "board",
    "boards",
    "cvpcb",
    "libraries",
    "meta",
    "net_settings",
    "pcbnew",
    "schematic",
    "sheets",
    "text_variables"
  ]
}
```

Artifacts:
- `$HOME\ai-kicad\spikes\probe_workspace\probe.kicad_pro`

### schematic_creation — PASS

Authored .kicad_sch by S-expression; KiCad exported netlist and BOM

```json
{
  "path": "spikes\\probe_workspace\\probe.kicad_sch",
  "bytes": 14524,
  "symbols": [
    "R1",
    "D1",
    "J1"
  ],
  "netlist_components": [
    "D1",
    "J1",
    "R1"
  ],
  "netlist_nets": [
    "/GND",
    "/LED_A",
    "/VCC"
  ],
  "bom_rows": [
    "D1",
    "J1",
    "R1"
  ]
}
```

Artifacts:
- `$HOME\ai-kicad\spikes\probe_workspace\probe.kicad_sch`
- `$HOME\ai-kicad\spikes\probe_workspace\probe.net`
- `$HOME\ai-kicad\spikes\probe_workspace\bom.csv`

### pcb_creation — PASS

Created and reloaded a 2-layer .kicad_pcb with a 40x30 mm board outline

```json
{
  "path": "spikes\\probe_workspace\\probe.kicad_pcb",
  "footprints": 3,
  "tracks_and_vias": 7,
  "unconnected_before_save": 0,
  "bytes": 15375
}
```

Artifacts:
- `$HOME\ai-kicad\spikes\probe_workspace\probe.kicad_pcb`

### component_placement — PASS

Placed 3 library footprints; reference/value/position/pad-net survive save+reload

```json
{
  "footprints": [
    "D1",
    "J1",
    "R1"
  ],
  "positions": {
    "J1": [
      70.0,
      75.0
    ],
    "R1": [
      60.0,
      60.0
    ],
    "D1": [
      80.0,
      60.0
    ]
  },
  "pad_nets": {
    "J1.1": "/VCC",
    "J1.2": "/GND",
    "R1.1": "/VCC",
    "R1.2": "/LED_A",
    "D1.1": "/LED_A",
    "D1.2": "/GND"
  }
}
```

### routing — PASS

Routed all 3 nets on 2 layers (6 tracks + 1 via); connectivity reports 0 unconnected

```json
{
  "tracks_and_vias": 7,
  "unconnected": 0,
  "layers": [
    "F.Cu",
    "B.Cu"
  ]
}
```

### drc — PASS

Headless DRC via kicad-cli returns machine-readable JSON; fixture is clean (0 violations, 0 unconnected, 0 schematic-parity issues)

```json
{
  "violations": 0,
  "unconnected": 0,
  "schematic_parity": 0,
  "report": "spikes\\probe_workspace\\drc.json",
  "exit_code": 0
}
```

Artifacts:
- `$HOME\ai-kicad\spikes\probe_workspace\drc.json`

### fab_export — PASS

Exported all four fab artifact types: Gerbers, Excellon drill, BOM, pick-and-place

```json
{
  "gerbers": [
    "probe-B_Cu.gbl",
    "probe-B_Mask.gbs",
    "probe-B_Silkscreen.gbo",
    "probe-Edge_Cuts.gm1",
    "probe-F_Cu.gtl",
    "probe-F_Mask.gts",
    "probe-F_Silkscreen.gto",
    "probe-job.gbrjob"
  ],
  "drill": [
    "probe.drl"
  ],
  "pick_and_place": [
    "pick_and_place.csv"
  ],
  "bom": [
    "bom.csv"
  ],
  "pnp_rows": 3,
  "bom_rows": 3,
  "directory": "spikes\\probe_workspace\\fab"
}
```

Artifacts:
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-B_Cu.gbl`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-B_Mask.gbs`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-B_Silkscreen.gbo`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-Edge_Cuts.gm1`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-F_Cu.gtl`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-F_Mask.gts`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-F_Silkscreen.gto`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe-job.gbrjob`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\probe.drl`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\pick_and_place.csv`
- `$HOME\ai-kicad\spikes\probe_workspace\fab\bom.csv`

## Findings that shape the implementation

1. **No schematic Python API.** `pcbnew` exposes PCB objects only; there is no `SCH_SHEET`/`SCH_SYMBOL`/`eeschema` module. Schematics must be authored as `.kicad_sch` S-expressions (proven here: KiCad reads the generated file and exports a correct netlist and BOM).
2. **No PCB netlist-import API.** `pcbnew` has no netlist reader; the PCB must be built directly (nets via `NETINFO_ITEM`, pads assigned by number) and net names must match the schematic or `--schematic-parity` reports conflicts.
3. **DRC is a CLI capability.** `kicad-cli pcb drc --format json` returns structured violations, unconnected items and schematic-parity issues; this is the reliable headless gate for Task 3.
4. **Fab export is a CLI capability.** Gerbers, Excellon drill, CSV pick-and-place and CSV BOM all export headlessly with `kicad-cli`.
5. **No autorouter.** KiCad has no built-in autorouter exposed to scripting; routing must be computed by the agent (tracks/vias placed via `PCB_TRACK`/`PCB_VIA`).
6. **A DRC-clean 2-layer fixture is achievable.** 3 components, 3 nets, 6 tracks, 1 via, 0 DRC violations, 0 unconnected items, 0 parity issues.

## Limitations / not probed

- KiCad GUI (review/approval flow) cannot be exercised headlessly; approval gating must be enforced by the agent, not by KiCad.
- Copper zones / pours, teardrops, differential pairs, and >2 layers were not probed (out of v1 scope).
- The minimal `.kicad_pro` is accepted by `kicad-cli`; opening it in the GUI was not tested.
- Footprint/symbol availability depends on the installed KiCad libraries.
