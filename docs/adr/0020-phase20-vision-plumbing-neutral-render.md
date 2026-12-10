# ADR-0020: Phase 20 vision plumbing and neutral render architecture

Date: 2026-12-09
Status: Accepted

## Context

Phase 20 added the plumbing needed to inspect rendered geometry and send images to a vision-capable model without making the core CAD-specific or enabling autonomous critique loops.

## Decision

Keep Phase 20 as read-only visual inspection and human-in-the-loop verification plumbing. Automatic vision-driven retry or critique loops remain off by default until Spike F precision thresholds are met in Phase 23.

The shipped architecture is:

- CAD-neutral `ImageInput` values and a multimodal `HttpModelClient`.
- An `[agent.vision]` role that inherits `request_timeout_s` and other agent settings unless overridden.
- Pillow-based `prepare_image` for bounded image preparation.
- A headless STEP multi-view renderer and two-by-two contact sheet.
- `[renders]` manifest snapshots for generated views.
- Viewer `/api/renders/` and `/api/pending/renders/` endpoints.
- A Qt 5.15.15-safe FreeCAD panel thumbnail worker.

## Consequences

- The core remains CAD-neutral; rendering and image handling stay at the edges.
- Humans can inspect renders and pending candidates before approval.
- Vision output is advisory only; it does not trigger automatic retries or edits.
- The remaining manual `AGENTS.md` rule 4 update (`T20.21`) is an operator follow-up and is intentionally not performed here.
- Phase 23 must prove critique precision before any automatic vision loop is enabled.
