# Phase 22 baseline — live visual critic benchmark

Date: 2026-12-16. Starting HEAD: `51de143`.

This is the result of one live run of the eight public synthetic cases in
`tools/critic_cases.py`, scored exactly as pre-registered in
`docs/PHASE22_PLAN.md`. No private data, credentials, or local endpoint values
are recorded. Elapsed times include case building, rendering, and model calls.

## Run 1

Output: `evals/tmp/critic_run_s34_v1/` (machine-local and gitignored).

| case_id                    | expected       | verdict | high | medium | low | seconds |
| -------------------------- | -------------- | ------- | ---: | -----: | --: | ------: |
| clean_plate_holes          | clean          | PASS    |    0 |      0 |   0 |    65.9 |
| clean_u_channel_40mm_ends  | clean          | ISSUES  |    0 |      1 |   0 |   270.4 |
| clean_l_bracket_fillet     | clean          | PASS    |    0 |      0 |   0 |   421.9 |
| err_u_channel_wrong_axis   | planted high   | ISSUES  |    1 |      0 |   0 |    75.6 |
| err_u_channel_flanges_down | planted high   | ISSUES  |    1 |      0 |   0 |    90.3 |
| err_holes_wrong_face       | planted high   | ISSUES  |    1 |      0 |   0 |    95.6 |
| err_missing_holes          | planted high   | ISSUES  |    1 |      0 |   0 |     7.3 |
| err_missing_fillets        | planted medium | ISSUES  |    1 |      1 |   0 |   173.8 |

| metric                                |         value |
| ------------------------------------- | ------------: |
| TP / FP / TN / FN                     | 5 / 0 / 3 / 0 |
| Precision                             |         1.000 |
| High-severity precision               |         1.000 |
| False-positive rate on clean controls |         0.000 |
| Planted-error recall                  |         1.000 |

**GATE: PASS** — all three thresholds passed: high-severity precision >= 0.85,
clean-control false-positive rate <= 0.15, and planted-error recall >= 0.75.

The clean U-channel received one medium-severity finding. Under the
pre-registered definition this is not a false positive, which counts only
high-severity findings on clean controls; it remains visible in the raw report.
The planted fillet case received one high and one medium finding. All wrong-axis,
wrong-direction, wrong-face, and missing-hole planted errors were caught.

## Run 2

Not run. The bounded refinement rule permits a second run only after a Run 1
gate failure. No prompt or parser refinement was made, and no benchmark-specific
wording was added.

## Integration consequence

The measured gate permits `auto_repair = true` as the starting default. Repair
remains bounded to one attempt per step, uses high-severity findings only, and
preserves the last numerically verified revision on every failure. The live
U-channel integration proof is reported separately in the Session 34 result.
