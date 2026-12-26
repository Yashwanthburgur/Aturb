# ADR-0024: Part 4 Scope, Evidence Gate, and Grounded-UI Rule

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

Phases 19–23 established multi-step construction, a bounded visual critic, drawing-spec intake, and two thin client surfaces (the FreeCAD dock panel and browser viewer). Real-world probes and reviews exposed six open evidence and honesty problems that must be closed before presenting a demo-ready UI:

1. Construction step checks currently log free-text `verify_focus` strings as passed expectations without measuring `ChangeReport` / `EngineeringReport` deltas.
2. The visual critic defaults `auto_repair = True` without a measured clean-control false-positive rate (conflicting with ADR-0019's safety gate).
3. Coupled derived parameters trigger false drift advisories during parametric edits.
4. Drawing reader calls observed at 299–321 s raced a 300 s timeout with blind timeout retries, and reasoning models lacked per-role `extra_body` controls and reasoning-char telemetry.
5. Phase 21 multi-step vs. single-shot construction, Probe A re-runs, and the off-the-shelf agent (D4) baseline have not yet been measured and recorded.
6. Real-drawing reader/critic validation (Spike C/F) requires either recorded evidence or an explicit waiver ADR.

## Decision

Part 4 executes in six gated phases (Phases 24–29):

- **Phase 24 (Evidence & Honesty):** Close all six open problems above and record the D4 baseline (or explicit waiver ADR where an external endpoint is blocked) before starting UI v2 work.
- **Phase 25 (Job/Progress Backend):** Add a single-slot start/poll/cancel job API fed by `TraceRecorder` events, cooperative cancellation between model calls, job log persistence, empty-workspace boot, and socket disconnect cleanup, keeping legacy sync endpoints intact.
- **Phase 26 (FreeCAD Panel UI v2):** Make the FreeCAD dock panel the primary demo surface with a plan review → live steps → measured receipt → approve/reject loop, geometry-descriptor selection context (never `FaceN` names), and Windows PySide2 contrast/dropdown fixes.
- **Phase 27 (Browser Viewer Companion):** Keep the existing interactive WebGL viewer and 3-tab UI intact while adding live job progress, side-by-side drawing/render review, and a self-contained static HTML receipt report (`/api/report/{rev}.html`).
- **Phase 28 (Packaging & BYOK):** Add `/api/settings` (env-var key names only, never key values), endpoint probe, first-run wizard, Windows install script, FreeCAD Addon Manager `package.xml`, LICENSE, and BYOK/privacy/local-model docs.
- **Phase 29 (Pilot & Launch):** Ship a public L-bracket demo seed (keeping partner geometry strictly private), timed demo rehearsals, video, pilot protocol, and automated DoD checks.

### Grounded-UI Honesty Rule

Every verification badge or pass/fail status rendered by any client surface must come directly from a measured server field derived from the exported STEP / `EngineeringReport` / `ChangeReport`. Free-text step intent or unmeasured checks must always be labelled **Intent — not measured** (never shown as passed or verified).

### Deferred to Part 5

- Onshape and SolidWorks packs
- BOM generation, multi-user auth/sharing servers, mobile clients, and installer EXEs
- Autonomous multi-agent task boards and unverified live parameter sliders

## Consequences

- **Positive:** ATURB's core differentiator—every green badge is independently measured from the exported STEP—is enforced in code, trace events, and tests before UI polish begins.
- **Trade-off:** UI v2 work waits until Phase 24 evidence items are recorded or explicitly waived, and cooperative cancellation stops between model calls rather than mid-stream.
