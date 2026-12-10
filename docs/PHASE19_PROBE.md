# Phase 19 probe results — construction and perception before building

Status: complete, with Spike C and Spike F deferred.

This report records aggregate results only. The probe subject was a 9-bend formed sheet-metal bracket. No customer identity, private file path, drawing text, or part-specific dimensions are reproduced here.

## Probe A — one-shot construction ceiling

Five independent one-shot generation runs were attempted against a complete, unambiguous specification.

- Valid single solids: **0 / 5**.
- Checks passed: **0 / 5** in every run; min / median / max = **0 / 5**.
- Emitted code tokens: **0**.
- Failure class: model reasoning stall/loop, not transport failure.

A verified transport diagnostic separated endpoint health from model behavior:

- Minimal non-streaming health ping returned `HTTP 200` in `3.12 s`, with `finish_reason = stop`.
- The exact Probe A prompt over server-sent events returned `HTTP 200`, headers in `0.584 s`, and the first reasoning chunk in `0.792 s`.
- The stream produced `3,404` chunks and `28,048` reasoning characters, but `0` content characters over `1,390.65 s`, closing without `finish_reason` or `[DONE]`.

The client was hardened afterward with `request_timeout_s = 300.0` and `MAX_TIMEOUT_RETRIES = 1`, so hung reasoning calls fail cleanly instead of stalling for many minutes.

## Probe B — targeted engineering edits

Six shop-style edit tasks were run three times each against a verified parametric oracle: **18 runs total**.

- Overall pass rate: **17 / 18** (`94.4%`).
- Mean score: **0.988**.
- Tokens: **182,847 input** and **101,510 output**.
- Five of six tasks passed **3 / 3** with score `1.000`.
- The single failing task was the full-thickness change: **2 / 3**, score `0.778`, caused by unrequested parameter drift on a coupled relief parameter.

## Spike D — headless sheet-metal bend, unfold, and DXF

Result: **Path A partial**.

- FreeCAD SheetMetal addon `v0.8.30` can run bend, V1 unfold, STEP export, and DXF export headless under `freecadcmd.exe` on simple one-bend geometry.
- The V1 unfold matched the analytical K-factor target with `0.0 mm` delta on that simple case.
- Unfolding a complex nine-bend solid constructed in pure `PartDesign` fails the V1 unfolder.
- The V2 unfolder requires `networkx`, which is absent from FreeCAD's bundled Python.

## Spike C and Spike F — perception and critique

**Deferred (pending drawing image; tracked as Phase 23 entry gate).**

No drawing image was present in the private probe folder, so no perception or critique scores are reported. No values are estimated or fabricated.

## Key takeaway

Parametric editing on a complex part already works at **94.4%**, while one-shot creation hits a **0 / 5** reasoning ceiling. The highest-leverage next step is therefore **incremental, verified feature-by-feature construction (Phase 21)**, not autonomous vision critique or native sheet-metal output first.

## Decision records

- [ADR-0019: Phase 19 reality probe and roadmap priority](adr/0019-phase19-reality-probe-roadmap-priority.md)
- [ADR-0020: Phase 20 vision plumbing and neutral render architecture](adr/0020-phase20-vision-plumbing-neutral-render.md)
- [Phase 19 plan](PHASE19_PLAN.md)
