# Phase 23 — Eyes: drawing intake and confirmed engineering intent

## Status

- **Phase 23A (Eyes core + CLI): Implemented.**
- **Phase 23B (Viewer API, browser panel, FreeCAD `#AturbDockPanel`
  `DrawingSpecCard`, and `aturb construct --spec`): Implemented.**
- **Dual-read semantic reconciliation + 4-image tiling cap: Implemented.**

The drawing-spec boundary is recorded in
[ADR 0022](adr/0022-drawing-spec-boundary.md), and the observed reader results
are in the [Phase 23 baseline](PHASE23_BASELINE.md).

## Purpose

Phase 23 reads drawings into declarative intent: no operations layer, geometry
language, design graph, or autonomous construction. The reader is bounded.

## `spec.toml` and `spec.md` contract

The files represent the same frozen `DrawingSpec`: validated TOML for machines
and Markdown for human review. Both describe WHAT only: summary, notes,
dimensions, tolerances, chains, and unknowns; never modeling instructions, API
calls, or build steps.

```toml
status = "pending"
source_file = "sheet.png"
summary = "Rectangular mounting plate"
prompt_version = "<prompt hash>"
[notes]
material = "unknown"
units = "mm"
projection_angle = "unknown"
scale = "unknown"
hole_diameters_mm = []
general_notes = []
[[dimensions]]
id = "overall_length"
feature = "overall length"
value = 70.0
unit = "mm"
tolerance = "+/-0.1"
view = "front"
confidence = "high"
[[chains]]
total_id = "overall_length"
part_ids = ["left_edge", "span", "right_edge"]
note = ""
[[unknowns]]
id = "u_projection"
field = "projection_angle"
question = "Is the drawing first-angle or third-angle?"
resolved_answer = ""
```

Optional numeric notes are omitted when unknown. Loading accepts a directory or
TOML path and validates values. Each file uses the shared atomic writer; the
pair is not a group transaction.

## Dual read and deterministic checks

The reader runs twice by default. Agreements gain high confidence; missing or
conflicting readings stay low confidence and create questions with both values.
Note conflicts become `unknown` or `None`, never a silent choice. One-pass mode
is diagnostic, not independent confirmation.

Deterministic checks cover projection uncertainty, duplicate IDs, chain sums
and units, hole sanity, thickness, and unit consistency. They never repair or
guess drawing intent.

## Human confirmation gate

Every read saves `pending`. Confirmation applies explicit `--set` overrides and
`--answer` clarifications; matching overrides resolve open unknowns. Open
unknowns or unknown projection block confirmation unless explicitly allowed.
Only confirmed intent becomes a requirement or drives measured checks.

Envelope aliases compare to measured bbox X/Y/Z in millimetres; inches convert
by 25.4. Hole count, sorted diameters, and single-solid state are checked from
the real `result.toml` manifest.

## Images and PDF

PNG and JPEG use the existing image encoder. Sheets over 2000 px on their long
side use 5% overlapping quadrants. With no declared cap, or a cap of at least
five, the request carries one overview and four tiles. A cap of four omits the
overview; smaller caps refuse large-sheet tiling. Pillow loads lazily.

PDF page one is optional through `pypdfium2` (BSD-3-Clause; PDFium licensing
remains the operator's responsibility). It is not installed by this phase.
Without it, the error asks for PNG/JPEG conversion or the optional package.
PyMuPDF and its `fitz` import are deliberately not used.

## Phase 23A and Phase 23B

Phase 23A delivers the core, CLI, ADR, and offline tests with generated images
and fake clients. Phase 23B may add viewer/panel upload and confirmation UI,
then a separately reviewed live drawing evaluation. No live cloud call or GUI
is part of Phase 23A acceptance.
