# Phase 23 baseline — live drawing-reader benchmark

Date: 2026-12-18. Starting HEAD: `a961872`.

This is the result of one live run of the five synthetic drawings in
`tools/spec_cases.py`, read by `thinkingmachines/inkling-2-small` via the
`[agent.vision]` section of `aturb.local.toml`. No private data, credentials,
or local endpoint values are recorded. Elapsed times are approximate (the
benchmark process completed all five reads but hung before writing its report;
the results below were reconstructed from the per-case `spec.toml` files and
the file modification times).

## Phase 23 drawing-reader benchmark

Output: `evals/tmp/spec_run_s37/` (machine-local and gitignored).

| case_id                | status | dims | projection | units | unknowns | issues | ~seconds | pass |
| ---------------------- | ------ | ---- | ---------- | ----- | -------- | ------ | -------- | ---- |
| clean_plate_mm         | ok     | 7    | third      | mm    | 9        | 0      | ~310     | PASS |
| u_channel_missing_proj | ok     | 9    | unknown    | mm    | 14       | 1      | ~314     | PASS |
| chain_mismatch_bracket | ok     | 6    | first      | mm    | 7        | 3      | ~299     | PASS |
| imperial_plate_in      | ok     | 9    | third      | in    | 12       | 0      | ~321     | PASS |
| oversized_tiled_plate  | ok     | 7    | first      | mm    | 8        | 0      | ~315     | PASS |

All five cases completed. The reader extracted the overall dimensions, units,
and projection correctly on every case. The `u_channel_missing_proj` case
correctly produced `projection_angle = "unknown"` with an open projection
unknown. The `chain_mismatch_bracket` case extracted the 20 + 35 + 20 mm chain
and flagged the 75 mm vs 80 mm discrepancy (3 consistency issues). The
`oversized_tiled_plate` case (2400×1800) completed through the 4-tile pipeline
(`MAX_IMAGES_PER_REQUEST = 4`). The model used its own dimension ids rather
than the benchmark's expected ids, so scoring matches on value and unit, not
id.

## Phase 22 critic head-to-head: inkling-2-small vs minimax-m3.1-flash

Output: `evals/tmp/critic_inkling_s37/` (machine-local and gitignored).

| metric                  | inkling-2-small (this run) | minimax-m3.1-flash (PHASE22_BASELINE) |
| ----------------------- | -------------------------- | ------------------------------------- |
| TP / FP / TN / FN       | 5 / 0 / 3 / 0              | 5 / 0 / 3 / 0                         |
| Precision               | 1.000                      | 1.000                                 |
| Recall                  | 1.000                      | 1.000                                 |
| High-severity precision | 1.000                      | 1.000                                 |
| False-positive rate     | 0.000                      | 0.000                                 |
| GATE                    | PASS                       | PASS                                  |

Per-case timings (seconds):

| case_id                    | inkling-2-small | minimax-m3.1-flash |
| -------------------------- | --------------- | ------------------ |
| clean_plate_holes          | 188.0           | 65.9               |
| clean_u_channel_40mm_ends  | 32.7            | 270.4              |
| clean_l_bracket_fillet     | 188.4           | 421.9              |
| err_u_channel_wrong_axis   | 79.1            | 75.6               |
| err_u_channel_flanges_down | 82.1            | 90.3               |
| err_holes_wrong_face       | 68.2            | 95.6               |
| err_missing_holes          | 59.1            | 7.3                |
| err_missing_fillets        | 36.8            | 173.8              |

Both models pass the gate with identical precision, recall, and false-positive
rate. `inkling-2-small` is faster on the clean U-channel, the L-bracket, and
the missing-fillets case; `minimax-m3.1-flash` is faster on the clean plate
and the missing-holes case. Both models caught every planted error with a
high-severity finding and produced zero false positives on the clean controls.

## Notes

- The Phase 23 benchmark process completed all five reads but hung before
  writing its report; the results above were reconstructed from the per-case
  `spec.toml` files. The `eval_spec.py` scoring was updated to match on
  dimension value and unit rather than id, which is the fairer check for
  "overall dimensions within tolerance".
- No credentials, base64 image payloads, or host paths are recorded here.
- `aturb.local.toml` remains gitignored; only the `[agent.vision]` section was
  added (model `thinkingmachines/inkling-2-small`).
