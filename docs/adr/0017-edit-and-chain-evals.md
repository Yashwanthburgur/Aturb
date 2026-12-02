# ADR-0017: Single-part edit and multi-step chain evaluations

Date: 2026-12-03
Status: Accepted

## Context

Single-part generation benchmarks only tested creating parts from scratch. They did not measure whether an edit applied the requested change without drifting unaffected geometry, or whether a part survived sequential multi-step edits.

## Decision

Single-part edit tasks (`evals/edits/`) and multi-step edit chains (`evals/chains/`) pair a verified seed part with plain-language instructions and offline reference oracles (`oracle/`). Expectations (`expected_edit.toml`) are generated mechanically from exported STEP geometry and step-to-step parameter diffs via `tools/make_edit_expectations.py` and `tools/make_chain_expectations.py`. Workspaces are seeded without a model (`seed_workspace` / `aturb seed`), evaluated with automatic promotion (`aturb eval-edits`, `aturb eval-chains` with `--repeat`), and graded across nine neutral geometry, surface-topology, and parameter non-drift checks using `score_task()`. The agent never reads `oracle/` or `expected_edit.toml`.

## Consequences

Edit accuracy, parameter preservation, and multi-step compounding drift are measured reproducibly from neutral STEP geometry. Adding a new edit or chain task requires only a verified seed, unambiguous instructions, and an offline oracle.
