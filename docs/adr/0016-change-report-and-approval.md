# ADR-0016: Change report and approval

Date: 2026-12-02
Status: Accepted

## Context

An edit was promoted whenever the candidate was a valid single solid. Nothing
checked that the change happened or that the untouched features stayed the same.

## Decision

Every verified edit builds a `ChangeReport` — parameters, measured STEP facts, face
counts by surface type and advisory DFM changes — and persists it atomically as
`change_report.toml` in the revision folder. An interactive edit (`aturb edit` by
default and the browser viewer) needs an explicit approval: the candidate becomes
`pending` and the active revision stays on the parent. `approve` promotes it after
checking the parent and the manifest; `reject` marks it `rejected` and keeps the
folder. One pending revision blocks new edits and rollbacks; the evaluation and
assembly paths keep the automatic promotion.

## Consequences

An engineer sees measured proof of what changed before an edit becomes active. The
report is evidence, not a verdict: the reviewer decides what was intended.
