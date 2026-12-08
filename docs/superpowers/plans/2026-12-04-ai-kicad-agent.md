# AI KiCad Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An AI agent that takes a plain-English board description and autonomously produces a manufacturable KiCad design (schematic → netlist → placement → routing → DRC → fab files), gated by user approval before fab export.

**Architecture:** The agent drives KiCad's Python scripting API on a real KiCad project (design decision: Option 1). The agent autonomously decides all circuit design content from user intent; the user approves the final design before export.

**Tech Stack:** Python (KiCad scripting API), LLM API, KiCad 7+ (exact version TBD).

**Spec:** `$HOME\ai-kicad\docs\superpowers\specs/2026-12-04-ai-kicad-agent-design.md`

## Global Constraints

- User approval required before fab export (G5).
- Output must be a real KiCad project (G2).
- Design must pass DRC before fab export (G3).
- Fab export includes Gerbers, Excellon drill, BOM, pick-and-place (G4).
- Agent autonomously decides circuit design content from user intent (user-confirmed autonomy decision).

## Review Focus

The spec implies failure modes no task's tests exercise — each gets a pinning test in the owning task:

1. No fab export without user approval — owning task: Task 4. Test: export refuses unapproved design.
2. No export on DRC violations — owning task: Task 3. Test: export blocked when DRC fails.
3. Fab artifact completeness — owning task: Task 4. Test: all four artifact types produced.
4. Agent autonomy boundary — owning task: Task 2. Test: intent → design ops path.
5. Functional correctness (anti-goal) — owning task: Task 5. Acceptance: 555 flasher end-to-end.

## Tasks

### Task 1: Spike KiCad Python API capabilities

**Files:**
- Create: `$HOME\ai-kicad\spikes/kicad_api_probe.py`

**Interfaces:** None (spike).

- [ ] **Step 1: Write probe script** exercising KiCad Python API: project/schematic/PCB creation, component placement, routing, DRC, fab export.
- [ ] **Step 2: Run probe** against installed KiCad; record results.
- [ ] **Step 3: Save capability report.**

### Task 2: Design agent loop — intent → design ops → KiCad project

**Files:**
- Create: `$HOME\ai-kicad\src/ai_kicad/design/ops.py`
- Create: `$HOME\ai-kicad\src/ai_kicad/design/apply.py`
- Create: `$HOME\ai-kicad\src/ai_kicad/agent/loop.py`
- Test: `$HOME\ai-kicad\tests/ai_kicad/design/test_apply.py`

**Interfaces:**
- Consumes: `UserIntent` (plain-English description), KiCad project handle.
- Produces: design ops; applied design mutation.

- [ ] **Step 1: Write failing test** `test_apply_ops_updates_fake_project`.
- [ ] **Step 2: Run test** — expected FAIL.
- [ ] **Step 3: Implement ops application.**
- [ ] **Step 4: Run test** — expected PASS.
- [ ] **Step 5: Save.**

### Task 3: DRC gate — block export on violations

**Files:**
- Create: `$HOME\ai-kicad\src/ai_kicad/design/drc.py`

**Interfaces:**
- Consumes: KiCad project (design under check).
- Produces: `DRCReport` (violations), `canExport(drc: DRCReport) -> bool`.

- [ ] **Step 1: Write failing test** `test_export_blocked_when_drc_violations`.
- [ ] **Step 2: Run test** — expected FAIL.
- [ ] **Step 3: Implement DRC check + export gate.**
- [ ] **Step 4: Run test** — expected PASS.
- [ ] **Step 5: Save.**

### Task 4: Fab export behind user approval gate

**Files:**
- Create: `$HOME\ai-kicad\src/ai_kicad/fab/export.py`

**Interfaces:**
- Consumes: approved design (KiCad project), user approval token.
- Produces: fab artifacts — Gerbers, Excellon drill, BOM, pick-and-place.

- [ ] **Step 1: Write failing test** `test_fab_export_requires_approval`.
- [ ] **Step 2: Run test** — expected FAIL.
- [ ] **Step 3: Implement fab export (Gerbers, Excellon, BOM, PnP) + approval gate.**
- [ ] **Step 4: Run test** — expected PASS.
- [ ] **Step 5: Save.**

### Task 5: v1 acceptance — 555 LED flasher end-to-end

**Files:**
- Create: `$HOME\ai-kicad\tests/ai_kicad/acceptance/test_end_to_end.py`

**Interfaces:**
- Consumes: user intent, installed KiCad.
- Produces: working 555 LED flasher board files.

- [ ] **Step 1: Write acceptance test/script** for full loop (intent → design → DRC → approved → fab files).
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Wire agent loop + DRC gate + export into runnable pipeline.**
- [ ] **Step 4: Run** — expected PASS / record blocker.
- [ ] **Step 5: Save.**

---

## Self-Review

- **Spec coverage:** G1 (autonomous design) → Task 2; G2 (native KiCad project) → Task 2/4; G3 (DRC before export) → Task 3; G4 (fab artifacts) → Task 4; G5 (user approval) → Task 4; autonomy decision → Task 2; functional-correctness anti-goal → Task 5.
- **Step scan:** each step is one action with a checkable result; no step decides two things.
- **Type consistency:** `DRCReport`, `canExport(drc) -> bool`, fab-export-consumes-approval — consistent across Tasks 3/4.
- **Review Focus:** each of the five lines has a pinning test assigned to a owning task.
- **Proportion:** plan is step-oriented, not a transcript of code.

Plan saved to `$HOME\ai-kicad\docs\superpowers/plans/2026-12-04-ai-kicad-agent.md`.
