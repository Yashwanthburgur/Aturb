# Phase 19 plan — measure construction and perception before building

Status: pre-registered before any probe is run. Written on HEAD `5add4c8`.
This document is a plan and a set of pre-registered decision rules, not a
result. Numbers recorded here are thresholds chosen in advance, not
measurements.

## Goal

Measure construction and perception separately on one real formed
sheet-metal saddle bracket before building new capability layers, and
report all numbers honestly whatever they are.

## Confidentiality rule

Written customer permission is required before storing proprietary drawings
or sending either raw drawings OR drawing-derived text/code to cloud
models. No probe, spike, or eval in this phase may bypass this rule.
`evals/private/` is gitignored; see `evals/PRIVATE.md`. Public docs may
only carry aggregate numbers from private material.

## The three small-sample diagnostic probes

These are diagnostic probes, not statistical reliability guarantees. The
×5 / ×3 sample sizes are chosen to surface gross failure modes cheaply;
they cannot bound variance and must not be quoted as reliability figures.

- Probe A — construction ceiling from a hand-written "perfect eyes" spec
  (5 runs). Measures whether the agent can build the part when the spec is
  unambiguous and complete.
- Probe B — 6 shop-style edits on a hand-built oracle (3 repeats).
  Measures whether the agent can apply realistic edits to a known-good
  model.
- Probe C / Spike C — raw drawing read by a vision model (3 runs), scored
  per dimension. Measures perception of the drawing itself.

## Oracle guardrails

- Timebox the hand-built oracle (`T19.06`–`T19.08`) to at most 5 agent
  sessions; if unconverged, stop and record the finding as an honest
  Spike D / construction verdict.
- Every dimension or ambiguity clarified while building the oracle MUST be
  added back into `requirement.md` before running Probe A, so Probe A
  measures construction capability rather than spec ambiguity.
- Record the source and bend-allowance / K-factor assumption behind any
  flat-pattern numbers in `truth.toml`.

## The three spikes and the pre-registered visual bar

- Spike D — FreeCAD SheetMetal addon headless bend + unfold + DXF.
- Spike E — neutral STEP renderer with numpy + Pillow. Pre-registered
  "good enough" bar for `T19.19`/`T20.12`: a human reviewer can identify
  the bend direction of all 9 bends and all 4 ear positions from the
  render / contact sheet alone.
- Spike F — vision critique signal comparing the oracle render vs a
  deliberately wrong Probe A render.

## Pre-registered phase-ordering decision heuristics

`# starting thresholds` — chosen in advance, revisited only with recorded
evidence:

- Construction ceiling < 60% of checks -> default order
  (`19 -> 20 -> 21 (+L) -> 22 -> 23 -> 24 -> 25 -> 26`).
- Construction >= 80% and perception < 80% -> perception is the bottleneck
  (`23` right after `20`, then `21` and `22`).
- Both >= 80% -> keep default order, pulling `24` (sheet metal) ahead of
  `22`.
- Otherwise -> default order.

## Notes carried forward to Phases 20–21

- Keep estimated vs actual image tokens separate (`T20.04`).
- Investigate a CPU z-buffer if the painter's algorithm shows occlusion
  errors (`T20.09`).
- Reuse the Phase 15 approval flow and regenerate Step 1 on failure
  (`T21.10`/`T21.14`).
- State that step checks are necessary-not-sufficient (`T21.01`).
- Verify non-saturation before `T21.18` (with bracket ×5).
