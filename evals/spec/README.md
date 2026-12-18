# Phase 23 drawing-reader benchmark

Five deterministic synthetic 2D engineering drawings in `tools/spec_cases.py`
score the drawing reader (`aturb/agent/spec_read.py`) on declarative intent
extraction only: overall dimensions, hole callouts, material, units, projection
and scale. No CAD system is named and no geometry is built.

| case_id                  | what it tests                                  |
| ------------------------ | ---------------------------------------------- |
| `clean_plate_mm`         | clean mm plate, third-angle, four holes        |
| `u_channel_missing_proj` | projection omitted -> `unknown` + open unknown |
| `chain_mismatch_bracket` | chain 20+35+20 != 80 overall                   |
| `imperial_plate_in`      | inch units and inch hole callouts              |
| `oversized_tiled_plate`  | 2400x1800 sheet -> 4-tile pipeline             |

## Run

```bash
# offline, deterministic canned replies (no API call)
uv run python tools/eval_spec.py --out evals/tmp/spec_run --dry-run

# live reader against the configured [agent.vision] model
uv run --no-sync --env-file .env python tools/eval_spec.py \
    --out evals/tmp/spec_run --config aturb.local.toml --passes 2
```

Flags: `--case <id>` runs one case (repeatable, comma-separated), `--passes 1`
runs a single diagnostic read, `--dry-run` uses canned replies.

Each case writes `<out>/<case_id>/drawing.png`; the run writes
`spec_eval_results.json` and `spec_eval_report.md` under `--out`. Outputs under
`evals/tmp/` are machine-local and gitignored. No credentials, base64 image
payloads, or host paths are recorded.
