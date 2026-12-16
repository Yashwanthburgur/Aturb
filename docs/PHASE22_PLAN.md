# Phase 22 plan — measure the visual critic before enabling repair

Status: pre-registered before any critic-driven repair is wired into
`construct.py`. Written on HEAD `ca556ab`. This document is a plan and a set
of pre-registered decision rules, not a result. Numbers recorded here are
thresholds chosen in advance, not measurements.

## Principle

Renders are evidence, never a verdict. The visual critic is advisory until
measured. Planner, coder, reader and critic are model calls, not agents.

## Goal

Measure visual critic precision and recall on a planted-error suite BEFORE
enabling critic-driven repair in `construct.py`. Report all numbers honestly
whatever they are.

## Pre-registered acceptance gates

`# starting thresholds` — chosen in advance, revisited only with recorded
evidence:

- **High-severity precision >= 0.85** — at least 85% of high-severity flags
  are true planted errors, not hallucinations.
- **False-positive rate on clean controls <= 0.15** — clean parts should not
  trigger unnecessary high-severity repairs.
- **Planted-error recall >= 0.75** — catches at least 6 of 8 planted errors,
  including wrong-axis bends and wrong-face holes.

## Benchmark cases

The suite lives in `evals/critic/` and is built by `tools/critic_cases.py`.
It is deterministic, CAD-neutral and offline: every case is a synthetic STEP
file built with build123d and rendered with `aturb/verify/render.py`.

| case_id                      | kind                | planted error                                             |
| ---------------------------- | ------------------- | --------------------------------------------------------- |
| `clean_plate_holes`          | clean               | none                                                      |
| `clean_u_channel_40mm_ends`  | clean               | none                                                      |
| `clean_l_bracket_fillet`     | clean               | none                                                      |
| `err_u_channel_wrong_axis`   | planted high        | flanges on the 80 mm long sides instead of the 40 mm ends |
| `err_u_channel_flanges_down` | planted high        | one flange bends downward (Z-channel)                     |
| `err_holes_wrong_face`       | planted high        | holes on a vertical flange instead of the base            |
| `err_missing_holes`          | planted high        | zero holes instead of four                                |
| `err_missing_fillets`        | planted medium/high | sharp corners instead of 12 mm fillets                    |

## Scoring definitions

- **TP** — a planted-error case that the critic flags with at least one
  finding of the planted severity or higher.
- **FP** — a clean control that the critic flags with at least one
  high-severity finding.
- **TN** — a clean control that the critic passes (no high-severity finding).
- **FN** — a planted-error case that the critic passes.
- **Precision** — TP / (TP + FP) over high-severity flags.
- **Recall** — TP / (TP + FN) over planted errors.
- **High-severity precision** — fraction of high-severity findings that are
  true planted errors.
- **False-positive rate** — FP / (FP + TN) over clean controls.

## Phase 22B integration rule

Only after all three gates pass:

- At most **1 critic-triggered repair per step**.
- Only on **`high` severity** findings.
- If any gate fails, the critic stays **advisory-only**: findings are logged
  and shown, never used to trigger a repair.
