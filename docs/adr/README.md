Architecture decision records, one per decision. Each record states the context,
the decision and the consequences, and records only behaviour that is
implemented and verified.

- [ADR-0001: Code first](0001-code-first.md) — the model writes CAD code; there is no intermediate language and no tool per CAD operation.
- [ADR-0002: FreeCAD first](0002-freecad-first.md) — FreeCAD, run headless, is the first backend pack.
- [ADR-0003: Two Python environments](0003-two-pythons.md) — the core runs in the uv environment, part files run inside the CAD.
- [ADR-0004: Runner contract](0004-runner-contract.md) — one runner boundary; a runner never exposes CAD operations.
- [ADR-0005: Checks run on STEP](0005-checks-on-step.md) — correctness is judged only from the exported STEP.
- [ADR-0006: Task identity and answer schema](0006-task-identity-and-answer-schema.md) — the task ID and the part ID are separate, and the answer schema has five keys.
- [ADR-0007: Selection rule and helper boundary](0007-selection-rule-and-helper-boundary.md) — geometry is selected by its geometric properties; the helper selects, measures and asserts, and never creates a feature.
- [ADR-0008: Exclude expectations from the prompt](0008-exclude-expectations-from-prompt.md) — the expected values of the evaluator never reach the prompt.
- [ADR-0009: The bounded improvement loop](0009-bounded-improvement-loop.md) — the agent may try again a bounded number of times, and the repair feedback carries only what the candidate itself measures.
- [ADR-0010: Expectation-free arbitrary-prompt generation](0010-arbitrary-prompt-generation.md) — arbitrary requirements generate source and measured artifacts without evaluation fixtures or a correctness score, with isolated output on every attempt.
- [ADR-0011: Live STEP viewer and the client boundary](0011-live-step-viewer-and-client-boundary.md) — the browser viewer, the loopback-only server and the UI live in `clients/viewer/`; the core stays neutral, and the mesh comes from the verified neutral STEP tessellation.
- [ADR-0012: Iterative editing and the revision history](0012-iterative-editing-and-revisions.md) — every edit builds a new immutable `revisions/rNNNN/` workspace, `history.toml` names the active one, and a rollback selects a verified revision without deleting the later ones.
- [ADR-0013: Multi-part assemblies](0013-assemblies.md) — every part stays standalone and is built through the runner contract; an assembly is a portable manifest, composed and verified neutrally on exported STEP files, and an edit is promoted only when the whole assembly verifies.
- [ADR-0014: The assembly agent](0014-assembly-agent.md) — the assembly edit is one stateless message with an exact text delimiter contract, a bounded repair loop that replaces the feedback with the exact failures, and a non-destructive promotion into an immutable revision history.
- [ADR-0015: Lazy CLI startup and shared safety primitives](0015-lazy-cli-startup-and-shared-safety.md) — the heavy geometry modules load only when a command measures, all seven subcommands take `--config`, one module owns atomic single-file persistence and one owns the viewer HTTP guards, and the viewer panels follow the manifest.
- [ADR-0016: Change report and approval](0016-change-report-and-approval.md) — every verified edit persists a measured change report, and an interactive edit waits for an explicit approval before it becomes the active revision.
- [ADR-0017: Single-part edit and multi-step chain evaluations](0017-edit-and-chain-evals.md) — edit tasks and eight-step chains measure requested changes, parameter preservation and compounding drift from neutral STEP geometry.
- [ADR-0018: FreeCAD panel](0018-freecad-panel.md) — a thin PySide dock client of the viewer server's loopback JSON API; it imports nothing from `aturb/` or `clients/viewer/`, runs HTTP on a background `QThread`, and previews pending candidates before approval.
- [ADR-0019: Phase 19 reality probe and roadmap priority](0019-phase19-reality-probe-roadmap-priority.md) — Phase 21 incremental construction is the next capability; Phase 23 stays gated on perception evidence and Phase 24 on a viable sheet-metal unfold path.
- [ADR-0020: Phase 20 vision plumbing and neutral render architecture](0020-phase20-vision-plumbing-neutral-render.md) — Phase 20 provides read-only visual inspection and human-in-the-loop verification; automatic vision critique remains off by default.
- [ADR-0021: Bounded visual critic in incremental construction](0021-visual-critic.md) — the measured Phase 22 gate enables one high-severity repair per step with verified-revision preservation and explicit vision-endpoint safety.
- [ADR-0022: Drawing spec boundary and human confirmation](0022-drawing-spec-boundary.md) — drawing intake records WHAT never HOW, dual-read disagreements become questions, and only human-confirmed intent can drive requirements or measured checks.
