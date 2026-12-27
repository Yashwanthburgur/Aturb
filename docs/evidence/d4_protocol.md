# D4 Off-the-Shelf Agent Baseline Protocol (ADR-0024)

## Purpose

Defines a repeatable, CAD-neutral baseline procedure for comparing an
off-the-shelf coding/CAD agent (D4) against ATURB's `generate_part` /
`construct_part` workflows without leaking task expectations into prompts.

## Scope & Waivers

- Follows ADR-0024: Part 4 evidence gates must be recorded or explicitly waived
  before starting UI v2 work.
- All runs record: task ID, agent/model identifier, wall-clock seconds,
  build status, exported STEP path (when present), and scored outcome.
- If an external model endpoint or CAD harness is unavailable, record a
  `waived` or `error` entry rather than fabricating scores.

## Input Record Format (JSONL)

Each line in a D4 runs file is a JSON object:

```json
{
  "task_id": "plate_2holes",
  "status": "passed",
  "score": 1.0,
  "elapsed_s": 12.4,
  "model": "d4-baseline",
  "notes": ""
}
```

Allowed `status` values: `passed`, `failed`, `error`, `waived`.

## Scoring & Exit Contract

- `tools/d4_score.py --runs <runs.jsonl> --out <dir>` computes:
- `total`, `active`, `passed`, `failed`, `errors`, `waived`
- `pass_rate` (over non-waived runs; `0.0` when denominator is 0)
- `mean_score` (over non-waived runs; `0.0` when denominator is 0)

- Writes `d4_summary.json` and `d4_summary.md`.
- Exits `0` when at least one non-waived run is recorded and `errors == 0`;
  exits `1` otherwise.
