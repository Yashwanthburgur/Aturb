# Visual critic planted-error benchmark

Deterministic, CAD-neutral, offline benchmark for the Phase 22 visual critic.
Every case is a synthetic STEP file built with build123d by
`tools/critic_cases.py` and rendered with `aturb/verify/render.py`. No CAD
system is required and no network call is made to build the fixtures.

## Cases

| case_id                      | kind    | planted severity | requirement summary                                                       | planted error                   |
| ---------------------------- | ------- | ---------------- | ------------------------------------------------------------------------- | ------------------------------- |
| `clean_plate_holes`          | clean   | —                | 80×40×6 plate, 4×Ø6 corner through-holes                                  | none                            |
| `clean_u_channel_40mm_ends`  | clean   | —                | 80×40×2 base, two 25 mm upward flanges on the 40 mm ends, 2×Ø6 base holes | none                            |
| `clean_l_bracket_fillet`     | clean   | —                | 60×40×4 L-bracket, 20 mm flange, 2 mm fillet on the top outer corner      | none                            |
| `err_u_channel_wrong_axis`   | planted | high             | same as `clean_u_channel_40mm_ends`                                       | flanges on the 80 mm long sides |
| `err_u_channel_flanges_down` | planted | high             | same as `clean_u_channel_40mm_ends`                                       | one flange bends downward       |
| `err_holes_wrong_face`       | planted | high             | same as `clean_u_channel_40mm_ends`                                       | holes on a vertical flange      |
| `err_missing_holes`          | planted | high             | 80×40×6 plate, 4×Ø6 corner through-holes                                  | zero holes                      |
| `err_missing_fillets`        | planted | medium           | 60×40×10 block, 12 mm fillets on all four vertical edges                  | sharp corners                   |

## Running

```sh
uv run python tools/eval_critic.py --out <dir> [--config aturb.local.toml] [--dry-run]
```

- Builds each case's STEP into `<out>/<case_id>/part.step`.
- Renders the 4 views and a 2×2 `sheet.png` per case.
- Runs `critique_renders` (or deterministic canned replies with `--dry-run`).
- Prints a table and `GATE: PASS / FAIL`, and writes
  `<out>/critic_eval_report.md` and `<out>/critic_eval_results.json`.

The acceptance gates are pre-registered in `docs/PHASE22_PLAN.md`.
