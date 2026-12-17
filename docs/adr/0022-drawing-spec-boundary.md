# ADR-0022: Drawing spec boundary and human confirmation

Date: 2026-12-16 | Status: Accepted

## Context

Drawings carry dimensions, tolerances, projection, and title-block facts that a
text requirement may omit. Vision readings can disagree; unclear values must
never become invented values.

## Decision

Persist intake as `spec.toml` and `spec.md`. The records describe WHAT the part
is, never HOW to model it: no operations, intermediate geometry language, API
calls, or build steps. The reader is one bounded vision role, not a workflow.

Run two reads by default. Agreements are retained; missing or conflicting
readings become a `SpecUnknown`, and conflicting notes become `unknown` or
`None`. Checks report inconsistencies without repair. Results start `pending`.

A human confirms explicit overrides and answers; matching overrides resolve
open unknowns. Open unknowns or unknown projection block confirmation unless
explicitly allowed. Only confirmed intent drives requirements or measurements.

## Consequences

- Uncertainty survives review; requirement export and checks have a hard gate.
- Image traces contain metadata only, never encoded image payloads.
- Phase 23B user interfaces must reuse this same boundary and gate.
