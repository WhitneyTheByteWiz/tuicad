# TUICAD - Operator's Manual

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
- A terminal AI with the tuicad skill (Claude Code, Codex, any agent that
  loads SKILL.md) for designing any board that is not the built-in class.
  Your agent is the designer; TUICAD is the pipeline. No API key is needed
  by TUICAD itself - the AI is the one you already talk to.
- An approval secret, any string you choose, for the approval gate. Set the
  env var `tuicad_APPROVAL_SECRET` (or point `tuicad_APPROVAL_SECRET_FILE`
  at a file containing it). On Windows: "setx tuicad_APPROVAL_SECRET your-secret",
  then reopen the terminal.

## 2. Build a board (two paths)

**Path A - see the pipeline work (no AI involved):**

    cd the repo root
    tuicad.cmd "USB-powered 555-timer LED flasher, 4 LEDs, USB-C in, two mounting holes" --auto-approve

This builds the proven 555-flasher board class: KiCad builds the board and
schematic, DRC runs, and - once you approve - the fab package is filed.

**Path B - build YOUR board (the point of TUICAD):**

Open this repo in your terminal AI (Claude Code, Codex, any agent that loads
SKILL.md) and ask it to design your board. Your agent is the designer: it
chooses the topology, parts and values, writes the design ops, and drives
this pipeline. It reads DRC failures and fixes the design until the board
is clean, then stops for your approval before anything ships.

There is no hosted LLM and no API key inside TUICAD. The intelligence is
your agent; TUICAD is the hands and the gates.

A note on honesty: the flasher class proves the machinery, not AI design.
When your agent writes the ops, that *is* the AI designing the board - and
the build report says which path produced it.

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

      python -m tuicad.fab.approval "PCB STORAGE ROOM/.../design/name.kicad_pcb" --schematic ".../name.kicad_sch"

  then pass the printed token with --approval-token.

If a design changes after approval (you edit it in KiCad), the token no
longer matches and export refuses. Re-run the approval for the new design.

## 7. When something goes wrong

- "no approval secret configured": set `tuicad_APPROVAL_SECRET` (see section 1)
  and reopen the terminal.
- "DRC blocked the build: N violations": the design your agent wrote did
  not pass. Read the violations (they carry nets and positions), have your
  agent fix the ops, and rebuild. Iterate; there is no retry loop inside
  TUICAD - the agent drives that loop.
- "incomplete fab artifacts": the export produced fewer files than
  expected. Re-run once; if it persists, the message names the output
  folder, so inspect it.
- The build succeeded but looks wrong: a plausible-but-wrong design. The
  board is a real KiCad file: edit it, then re-run DRC and export from
  your edit.

## 8. Extending it

- New board class: a planner (plan(intent) -> ops) plus a schematic
  writer, following the flasher class in
  tests/tuicad/acceptance/test_end_to_end.py. The pipeline accepts any
  class unchanged.
- AI-driven boards: install the tuicad skill in your agent harness. Your
  agent then writes the ops itself and drives the same pipeline - no new
  code needed, which is the point.
- Tests, from the repo root under KiCad's bundled Python:

      & "C:\Program Files\KiCad\10.0\bin\python.exe" -c "import sys; sys.path.insert(0, 'src'); import unittest; raise SystemExit(0 if unittest.TextTestRunner().run(unittest.defaultTestLoader.discover('tests', top_level_dir='.')).wasSuccessful() else 1)"

## 9. Where things live

    src/tuicad/
      design/ops.py        the design-operation schema (validated atomically)
      design/apply.py      applying ops to a real pcbnew project
      design/drc.py        the DRC gate (kicad-cli, fail-closed)
      fab/export.py        approval-gated fab export (verified artifacts)
      fab/approval.py      the user-facing approval issuer
      agent/loop.py        the design loop (planner protocol + run_design_loop)
      build.py             the build entry point and storage-room layout
    tests/                 the suite (53 tests; run command in section 8)
    tuicad.cmd     the launcher
    PCB STORAGE ROOM/      your builds (gitignored, regenerable)

The tuicad skill in your agent harness documents the KiCad
automation specifics for AI sessions working in this repo.
