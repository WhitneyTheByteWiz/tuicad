# AI KiCad Agent - Operator's Manual

Design a printed circuit board by describing it in everyday description. The agent
builds the schematic, routes the board, checks it against KiCad's real DRC,
holds it behind your approval, and files a complete, fab-ready package
(Gerbers, drill, BOM, pick-and-place, and 3D models) in one organized
folder per build.

Everything is real KiCad: the board opens in pcbnew, the schematic in
eeschema, the 3D model in the 3D viewer (raytraced render), and the fab
folder is what JLCPCB/Pcbway accept.

## 1. What you need

- KiCad 10 on Windows, installed at C:\Program Files\KiCad\10.0
- The repo: the repo root (commands below run from its root)
- NVIDIA_API_KEY, only for --planner llm mode. Set it once with
  "setx NVIDIA_API_KEY your-key", then reopen the terminal. The launcher
  tells you if it is missing.
- An approval secret, any string you choose, for the approval gate:
  "setx AI_KICAD_APPROVAL_SECRET your-secret"

## 2. Build a board (the one command)

    cd the repo root
    ai-kicad-build.cmd "what you want to build" --planner llm --auto-approve

Example:

    ai-kicad-build.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in, two mounting holes" --planner llm --auto-approve

What happens, in order: your description becomes a design specification,
the planner produces the circuit, KiCad builds the board and schematic,
and DRC runs. Any findings feed back to the planner, which repairs and
resubmits (up to 5 rounds). Your approval then gates the export, and the
Gerbers, drill, BOM, pick-and-place and 3D models are written and filed.

Two planner modes:

- --planner llm: the AI designs any board you describe. Needs
  NVIDIA_API_KEY.
- Default (no flag): deterministic mode, the proven 555-flasher board
  class. Use it to see the machinery with no API key and no latency.

A note on honesty: deterministic mode runs a design a script specified. It
proves the pipeline, not AI design. Only --planner llm is the AI designing
the board, and the build report says which one ran.

## 3. Find your build

Every build lands in PCB STORAGE ROOM\<name>-<timestamp>\:

    PCB STORAGE ROOM/launcher-ok-20261207-203036/
      spec.md                  the design spec this build ran from
      design/
        launcher-ok.kicad_pcb  the routed board (open in pcbnew)
        launcher-ok.kicad_sch  the schematic (open in eeschema)
        launcher-ok.kicad_pro  the KiCad project file
      fab/                     send this folder to the fab
        launcher-ok-F_Cu.gtl   plus the rest of the Gerber set (8 files)
        launcher-ok.drl        Excellon drill
        bom.csv                bill of materials (your order list)
        pick_and_place.csv     assembly coordinates
      3d/
        launcher-ok.glb        the 3D model (3D viewer, raytracing)
        launcher-ok.step       the MCAD exchange model
      report.md                DRC counts, artifacts, how to re-open and order

## 4. Review it (before you spend money)

1. Open the board, design\<name>.kicad_pcb, in pcbnew. Run Tools then DRC
   yourself. It should match the build report (0/0/0).
2. 3D check: View then 3D Viewer, then the raytrace button. Missing 3D on
   a part means that footprint has no 3D model assigned.
3. Read report.md for the DRC verdict and the artifact list.
4. Sanity-read bom.csv. It is your order list.

## 5. Order it

Zip the fab/ folder and upload it to JLCPCB or Pcbway together with
bom.csv and pick_and_place.csv for assembly. Leave 3d/ alone; that folder
is for you.

## 6. The approval gate (why exports need your say)

Nothing ships to disk without a signed approval token bound to the exact
design (board bytes plus schematic). Two ways to satisfy it:

- --auto-approve, for runs you are driving yourself with your secret set.
  The token is still issued by the approval layer, not by the export code.
- Manually, for anything you did not watch being built. The build prints
  the exact command to run, for example:

      python -m ai_kicad.fab.approval "PCB STORAGE ROOM/.../design/name.kicad_pcb" --schematic ".../name.kicad_sch"

  then pass the printed token with --approval-token.

If a design changes after approval (you edit it in KiCad), the token no
longer matches and export refuses. Re-run the approval for the new design.

## 7. When something goes wrong

- "NVIDIA_API_KEY is not set": llm mode without a key. Run
  "setx NVIDIA_API_KEY ...", reopen the terminal, retry.
- "DRC blocked the build: N violations": the planner did not converge in
  5 rounds. Simplify the ask ("2-layer board, through-hole parts") or
  retry; the repair loop is stochastic.
- 504 or a timeout from the endpoint: NVIDIA free-tier flakiness. Just
  re-run; the driver already falls through the model chain (step-5-preview,
  kimi-k3.1-pro, nemotron-ultra, nemotron-nano-omni).
- "incomplete fab artifacts": the export produced fewer files than
  expected. Re-run once; if it persists, the message names the output
  folder, so inspect it.
- The build succeeded but looks wrong: a plausible-but-wrong design. The
  board is a real KiCad file: edit it, then re-run DRC and export from
  your edit.

## 8. Extending it

- New board class: a planner (plan(intent) -> ops) plus a schematic
  writer, following the flasher class in
  tests/ai_kicad/acceptance/test_end_to_end.py. The pipeline accepts any
  class unchanged.
- Different LLM provider: write a driver returning
  complete(messages) -> str (see src/ai_kicad/agent/llm.py). The planner
  is provider-agnostic.
- Tests, from the repo root under KiCad's bundled Python:

      & "C:\Program Files\KiCad\10.0\bin\python.exe" -m unittest discover -s tests -t .

## 9. Where things live

    src/ai_kicad/
      design/ops.py        the design-operation schema (validated atomically)
      design/apply.py      applying ops to a real pcbnew project
      design/drc.py        the DRC gate (kicad-cli, fail-closed)
      fab/export.py        approval-gated fab export (verified artifacts)
      fab/approval.py      the user-facing approval issuer
      agent/loop.py        the design loop
      agent/llm.py         the LLM planner plus the NVIDIA driver
      agent/repair.py      the plan, DRC, repair loop
      build.py             the build entry point and storage-room layout
    tests/                 the suite (68 tests; run command in section 8)
    ai-kicad-build.cmd     the launcher
    PCB STORAGE ROOM/      your builds (gitignored, regenerable)

The ai-kicad-agent skill in your agent harness documents the KiCad
automation specifics for AI sessions working in this repo.
