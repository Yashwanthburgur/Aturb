# Phase 16 baseline — edit and chain evals on the committed HEAD

Date of the run: **2026-12-03**.
Commit of the run: `eec7f1b` — `feat(evals): persist portable summary.toml for eval-edits and eval-chains`.

This file is a record of one run of the Phase 16 edit and chain evals. It is
not a promise and not a target.

## What was run

- Single-part edits: `evals/edits`, results in `evals/results/p16_edits_r1`,
  `--repeat 1`.
- Multi-step chains: `evals/chains`, results in `evals/results/p16_chains_r2`,
  `--repeat 1`.
- Provider: `nvidia` — NVIDIA-hosted, OpenAI-compatible Chat Completions.
- Model: `minimaxai/minimax-m3.1-flash`.
- CAD backend: FreeCAD 1.0.1.
- The provider endpoint and the API key are machine-local and are not recorded
  here. The cost of every call is `0.0` because no price per million tokens is
  configured, so the cost is a configuration fact, not a measured bill.

## Single-part edits (`p16_edits_r1`)

| Metric          | Value |
| --------------- | ----- |
| Tasks           | 11    |
| Passed          | 11    |
| `mean_score`    | 1.000 |
| Attempts        | 12    |
| Input tokens    | 59172 |
| Output tokens   | 12942 |
| Parameter drift | none  |

## Multi-step chains (`p16_chains_r2`)

| Metric          | Value  |
| --------------- | ------ |
| Chains          | 3      |
| Chains passed   | 3      |
| Steps passed    | 24/24  |
| `mean_score`    | 1.000  |
| Attempts        | 26     |
| Input tokens    | 129285 |
| Output tokens   | 27829  |
| Parameter drift | none   |
| HTTP 429        | none   |

26 attempts for 24 steps: 22 steps passed on the first attempt and 2 steps
needed a second attempt (one in `plate_2holes_evolution`, one in
`ribbed_bracket_evolution`). No HTTP 429 was observed; the bounded retry and
`Retry-After` backoff of `ffced01` was in place for the run.

| Chain                      | Steps | Score | Attempts | Input tokens | Output tokens |
| -------------------------- | ----- | ----- | -------- | ------------ | ------------- |
| `flanged_hub_evolution`    | 8/8   | 1.000 | 8        | 40435        | 8583          |
| `plate_2holes_evolution`   | 8/8   | 1.000 | 9        | 41984        | 7814          |
| `ribbed_bracket_evolution` | 8/8   | 1.000 | 9        | 46866        | 11432         |

## The honesty note

This baseline is `--repeat 1`: one run per task and per chain, not a
three-repeat variance spread. It establishes the reference floor for Phase 17,
not a statistical estimate of the success rate. A model call is not
deterministic, so a new run may need more attempts, may drift a parameter or
may fail a step. The numbers above describe this one run on this date and
nothing more. The fixed task set under `evals/` and its independent
expectations remain the way to measure agent performance.
