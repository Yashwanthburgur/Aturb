# ADR-0021: Bounded visual critic in incremental construction

Date: 2026-12-16
Status: Accepted

## Context

Renders provide evidence, not verdicts. The pre-registered [Phase 22 gate](../PHASE22_PLAN.md)
required precision >= 0.85, clean false-positive rate <= 0.15, and recall >= 0.75.
The [live baseline](../PHASE22_BASELINE.md) measured 1.000, 0.000, and 1.000 (TP=5, FP=0, TN=3, FN=0), so Run 1 passed.

## Decision

Enable `auto_repair` by default, with at most one repair per step and only for
`high` findings; medium and low findings are advisory. A follow-up critique is
advisory and cannot trigger another repair. Preserve `valid_rev` before repair
and restore it on build, numeric, regression, or promotion failure, recording an
unresolved warning. Step 1 enters history first; later repairs start from the
pre-step parent while the verified candidate remains immutable.
Front ends auto-create a critic only with an explicit non-empty `[agent.vision]`
model, provider, or endpoint. CLI `--critic` allows the multimodal `[agent]`
fallback; `--no-critic` disables it. Shared token and cost caps precede every call. The critic is a bounded verification role, not an agent, under `AGENTS.md` rule 4.

## Consequences

- Findings and warnings are serialized without image payloads.
- Critic errors, missing renders, and budget exhaustion never fail valid steps.
- Text-only configurations never send images to non-vision endpoints.
- Failed repairs leave the verified revision active and synchronized.
