# ADR-0025: Default Visual Critic `auto_repair` to Off Until False-Positive Rate Is Measured

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

`CRITIC_DEFAULTS["auto_repair"]` was enabled by default after a small Phase 22 live run, without measuring the critic's false-positive rate on a clean-control set of verified renders. ADR-0019 requires that automated visual repair not be enabled by default unless false alarms are bounded, because false positives waste tokens and risk regressing already-verified geometry.

## Decision

1. Set `CRITIC_DEFAULTS["auto_repair"] = False` by default in `aturb/agent/config.py`.
2. Keep the visual critic diagnostic path available when configured explicitly (`[agent.critic] auto_repair = true`).
3. Re-enabling `auto_repair = True` by default requires measuring the critic on a clean-control set of at least 30 verified renders (`n >= 30`) with `FP_RATE_MAX = 0.05` (`# starting default`) and recording the evidence in `docs/evidence/phase24_critic_fp.md`.

## Consequences

- **Positive:** Verified builds are never mutated automatically by uncalibrated visual-critic alerts.
- **Trade-off:** Users who want automatic critic-driven repair must opt in via `[agent.critic] auto_repair = true` until clean-control evidence meets the `FP_RATE_MAX` threshold.
