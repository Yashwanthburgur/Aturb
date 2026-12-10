# ADR-0019: Phase 19 reality probe and roadmap priority

Date: 2026-12-09
Status: Accepted

## Context

Phase 19 measured construction and perception separately on a 9-bend formed sheet-metal bracket before committing to the next capability layer. The probe results are recorded in [Phase 19 probe results](../PHASE19_PROBE.md).

The one-shot construction ceiling was `0 / 5`, with a verified reasoning stall rather than a transport failure. Targeted edits on a verified parametric oracle passed `17 / 18` runs. Spike D showed that simple headless sheet-metal unfold works, while complex pure-`PartDesign` solids do not unfold with the available V1 path. Spike C and Spike F remain deferred because no drawing image was available.

## Decision

Prioritize **Phase 21 (Incremental Construction)** immediately as the primary capability next, ahead of autonomous vision critique loops (Phase 23) and native sheet-metal fabrication output (Phase 24).

### Phase 21 — Incremental Construction

Entry criteria:

- Phase 19 probe results are recorded and accepted.
- Phase 20 vision plumbing is available for read-only inspection.
- A verified parametric oracle and edit-evaluation harness exist.
- No private probe material is copied into prompts, docs, or tracked files.

Exit criteria:

- A step-by-step build workflow exists with verified intermediate checkpoints.
- Viewer construct endpoints live in a dedicated module separate from `clients/viewer/edit_api.py`.
- At least one complex part is built incrementally with every checkpoint verified.
- Existing edit evaluations do not regress.
- The workflow remains CAD-neutral at the core boundary.

### Phase 23 — Vision / Drawing Workflows

Entry criteria:

- Spike C and Spike F are completed, or explicitly waived with a recorded reason.
- Visual critique remains strictly advisory until false-positive rate is measured and shown to be low enough for the intended use.
- No automatic vision-driven retry or critique loop is enabled by default.

Exit criteria:

- Drawing-to-model assistance is available with human approval at each step.
- Aggregate perception and critique metrics are recorded without private geometry in public docs.
- Failure modes are documented and bounded.

### Phase 24 — Sheet-Metal and Flat-Pattern DXF

Entry criteria:

- Native SheetMetal bend features are evaluated, or `networkx` plus the V2 unfolder is evaluated.
- The team does not rely on unfolding pure `PartDesign` boolean solids as the primary path.

Exit criteria:

- A representative sheet-metal part produces a flat pattern and DXF headlessly.
- The K-factor assumption is documented.
- The path is covered by automated tests and does not require GUI interaction.

## Consequences

Phase 21 becomes the next capability investment. Phase 23 remains gated on perception evidence, and Phase 24 remains gated on a viable unfold path. The roadmap favors verified incremental construction over autonomous one-shot generation or unproven vision critique.
