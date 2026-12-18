# ATURB

ATURB is an AI agent that does mechanical CAD work on a person's behalf. You
describe a part, a change or an assembly edit in plain language. The agent
writes the project's CAD code, builds it in a real CAD system through a pack,
checks the result with neutral measurements it cannot influence, repairs its
own mistakes within a bounded loop, and presents a verified result you can
inspect, approve or undo.

ATURB is not a CAD program, not a text-to-mesh generator, not tied to one CAD
vendor, and not a replacement for an engineer's sign-off.

## What is in the repository today

| area        | what it is                                                                                                                                                     |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `aturb/`    | the CAD-neutral core: the runner contract, the neutral verification layer, the agent loop, the assembly layer, the evaluation runner and the workspace helpers |
| `packs/`    | the backend packs: `packs/freecad/` builds real geometry headless, `packs/stub/` copies a packaged fixture and needs no CAD at all                             |
| `clients/`  | the thin clients of the core: `clients/viewer/` is a zero-build, offline browser viewer served over loopback-only HTTP                                         |
| `evals/`    | the task sets: 10 single-part generation tasks, 11 single-part edit tasks, 3 eight-step edit chains and 2 coupled multi-part assembly tasks                    |
| `projects/` | example projects, including the demo project                                                                                                                   |
| `docs/`     | the architecture, the security model, the environment notes, the API notes and the decision records                                                            |
| `tools/`    | the lints and the size limit that guard the repository                                                                                                         |

## Core architectural invariants

1. **The core is CAD-neutral and language-neutral.** Everything specific to one
   CAD system lives in `packs/<name>/`. The core never names a backend.
2. **One runner contract.** A runner takes a build request and returns a build
   result. It never exposes CAD operations, so the contract survives a change
   of CAD.
3. **Correctness is judged only from the exported STEP.** The neutral
   verification layer measures the geometry itself, so a backend cannot pass a
   check by reporting its own success.
4. **The model writes CAD code.** There is no intermediate geometry language,
   no JSON geometry schema, no DSL and no agent-callable operations layer.
5. **Pack helpers select, measure and assert.** They never create a feature.
6. **The agent never reads the expectation file.** The evaluator is the only
   reader of the expected values, so the repair feedback cannot leak the
   answer.
7. **Every edit is an immutable revision, and an interactive edit waits for
   approval.** A rollback selects a verified revision and never deletes the
   later ones. An interactive edit builds a `pending` revision and becomes the
   active revision only after an explicit approval; the evaluation paths keep
   the automatic promotion.
8. **The viewer is a client.** The core gains no HTML, no CSS, no JavaScript
   and no HTTP server; the client imports the core, never the other way round.

## Quickstart

```text
uv sync
copy aturb.example.toml aturb.local.toml
```

Then edit `aturb.local.toml`: set `active_pack`, point `[packs.freecad] cmd`
at the command-line executable of your CAD installation (see
[`docs/ENVIRONMENT.md`](docs/ENVIRONMENT.md)), and fill in the `[agent]`
section with the provider, the model and the endpoint.

The API key is never written in the configuration file. The core reads it from
the environment variable that `api_key_env` names:

```text
set ATURB_AGENT_API_KEY=<your key>
```

Then build and check a part:

```text
uv run aturb build projects/demo plt0001
uv run aturb check projects/demo plt0001
```

## Commands

Every command that reads a configuration accepts `--config`, so one
configuration file drives the whole tool; the four history commands (`approve`,
`reject`, `history` and `rollback`) read only the workspace and need no
configuration. The exit codes are the same everywhere: `0` is success, `1` is a
failed build, a failed check, a failed task, an unsuccessful generation or an
edit that did not verify, and `2` is a configuration, pack or input error.

| command               | positional arguments                        | options                                                                                                           | exit codes                                                                            |
| --------------------- | ------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `aturb build`         | `project_dir` `part_id`                     | `--config`                                                                                                        | `0` built, `1` build failed, `2` config or pack error                                 |
| `aturb check`         | `project_dir` `part_id`                     | `--config`                                                                                                        | `0` every check passed, `1` a check failed, `2` config or pack error                  |
| `aturb assemble`      | `project_dir` `assembly_file`               | `--config`                                                                                                        | `0` assembled and verified, `1` the assembly failed, `2` config or pack error         |
| `aturb edit-assembly` | `project_dir` `assembly_file` `instruction` | `--config`                                                                                                        | `0` edited and promoted, `1` the edit was refused, `2` config, pack or agent error    |
| `aturb eval`          | `tasks_dir`                                 | `--config` `--results-dir` `--agent`                                                                              | `0` every task is `ok`, `1` a task failed or errored, `2` config, pack or input error |
| `aturb eval-edits`    | `edits_dir`                                 | `--results-dir` `--repeat` `--config`                                                                             | `0` every run passed, `1` a run failed or errored, `2` config, pack or input error    |
| `aturb eval-chains`   | `chains_dir`                                | `--results-dir` `--repeat` `--config`                                                                             | `0` every run passed, `1` a run failed or errored, `2` config, pack or input error    |
| `aturb generate`      | `[prompt]`                                  | `--prompt-file` `--out` `--part-id` `--max-attempts` `--config` `--pack`                                          | `0` generated, `1` the generation was unsuccessful, `2` config, pack or input error   |
| `aturb construct`     | (none)                                      | `--prompt` `--prompt-file` `--out` `--part-id` `--config` `--plan-only` `--plan-file` `--max-steps` `--no-render` | `0` constructed, `1` not verified, `2` config, pack or input error                    |
| `aturb edit`          | `workspace` `instruction`                   | `--auto-approve` `--config`                                                                                       | `0` edited, `1` the edit did not verify, `2` config, pack or input error              |
| `aturb seed`          | `part_file`                                 | `--out` (required) `--part-id` `--config`                                                                         | `0` seeded, `1` the seed did not verify, `2` config, pack or input error              |
| `aturb approve`       | `workspace` `revision_id`                   | —                                                                                                                 | `0` approved, `2` the revision was refused                                            |
| `aturb reject`        | `workspace` `revision_id`                   | —                                                                                                                 | `0` rejected, `2` the revision was refused                                            |
| `aturb history`       | `workspace`                                 | —                                                                                                                 | `0` the history was printed, `2` the history could not be read                        |
| `aturb rollback`      | `workspace` `revision_id`                   | —                                                                                                                 | `0` rolled back, `2` the revision was refused                                         |
| `aturb view`          | `workspace`                                 | `--config` `--port`                                                                                               | `0` the viewer stopped cleanly, `2` the workspace or the port was refused             |

`aturb eval --agent` runs the bounded agent loop over the task set instead of
building the committed candidates. `aturb generate` takes either a positional
prompt or `--prompt-file`, never both. `aturb construct` builds a part step by
step from a prompt, verifying each step before moving on; pass `--plan-only` to
stop after the plan, or `--plan-file` to run a saved plan. `aturb edit` builds a
`pending` revision and waits for an explicit approval unless `--auto-approve` is
given; `aturb approve` and `aturb reject` settle that pending revision.
`aturb seed` creates an editable workspace without calling a model. The edit and
chain evaluation commands accept `--repeat` for repeated, separately recorded runs.

## The viewer and the FreeCAD panel

`aturb view <workspace>` serves the open workspace over loopback-only HTTP and
prints the address. The port is chosen by the operating system by default; pin
it with `--port` (or the `ATURB_VIEW_PORT` environment variable), and pass
`--port 0` to ask the operating system for a free port:

```text
uv run aturb view projects/demo --config aturb.local.toml --port 8765
```

The FreeCAD panel (`clients/freecad_panel/`) connects to the same loopback
address and defaults to port `8765`, so `--port 8765` pairs the panel with the
viewer. The panel never imports the core; it talks to the viewer over HTTP.

For native sheet-metal parts the viewer unfolds the part automatically and
serves the flat pattern as a DXF at `GET /api/flat-pattern/dxf`; the panel's
**Export DXF** button downloads it. The manifest records the unfold under a
`[flat_pattern]` table (`status`, `flat_length_mm`, `flat_width_mm`,
`thickness_mm`, `bend_count`, `k_factor`, `method`, `dxf`), and the DXF is
written next to the part when the build succeeds.

## Drawing intake and visual review

### 2D drawing → confirmed spec → verified 3D model

- `aturb spec` and the viewer / FreeCAD **Attach Drawing** workflow read a
  drawing twice and reconcile the readings into a declarative spec.
- Confirmation is an explicit human gate: an unknown projection angle or open
  unknowns block confirmation, and `aturb construct --spec` requires a confirmed
  spec before it builds.
- After construction, the confirmed spec is checked against the measured
  `result.toml`; the CLI and Drawing Spec panel show the resulting pass/fail
  checks. See the [Phase 23 plan](docs/PHASE23_PLAN.md) and
  [drawing-spec boundary](docs/adr/0022-drawing-spec-boundary.md).

### Visual self-critique and SheetMetal flat patterns

- An optional `[agent.vision]` configuration enables the visual critic with the
  user's own multimodal endpoint; the commented template is in
  [`aturb.example.toml`](aturb.example.toml). The critic reviews rendered
  multi-view contact sheets, and bounded auto-repair preserves the last
  numerically verified revision when a repair fails.
- The FreeCAD pack preserves native SheetMetal bend and flange features while
  producing the flat pattern used by the existing DXF export.

The observed visual-critic and drawing-reader runs are recorded in the
[Phase 22 baseline](docs/PHASE22_BASELINE.md) and
[Phase 23 baseline](docs/PHASE23_BASELINE.md).

## Benchmarks

### The committed test and evaluation suite

These numbers are reproducible from a clean checkout and are what the
repository's own commands report.

- **1,902 tests are collected: 1,900 pass and 2 skip.** 88 of them are marked
  `freecad` and build real geometry in FreeCAD 1.0.1; the other 1,814 run
  with no CAD installed at all.
- **The evaluation suite holds 10 single-part generation tasks** in
  `evals/tasks/`, **11 single-part edit tasks** in `evals/edits/`, **3 eight-step
  edit chains** in `evals/chains/`, and **2 coupled multi-part assembly tasks**
  in `evals/assemblies/`. The six multi-feature single-part tasks are
  `bossed_plate_pocket`, `enclosure_housing`, `flanged_hub_counterbore`,
  `l_bracket_chamfer`, `ribbed_l_bracket` and `stepped_shaft`.

The commands that produce those numbers:

```text
uv run pytest -q
uv run pytest -m "not freecad" -q
uv run ruff check .
uv run python tools/size_limit.py
uv run python tools/agnostic_lint.py
```

### Observed live-model runs

**These are evidence from observed runs on the development machine, not a
committed CI guarantee.** They depend on a live provider, a live CAD
installation and a network, so no command in this repository reproduces them
offline and no test asserts them.

Against the model `minimaxai/minimax-m3.1-flash`:

- **6 of 6 complex single-part tasks scored `1.0`** in the Phase 11 run.
- **2 of 2 coupled assembly edits passed on Attempt 1** in the Phase 14 run.
  The edited `bushing_in_housing` assembly measured `133553.393334` mm³ in a
  bounding box of `80.0 x 80.0 x 26.5` mm, and the edited
  `pin_in_plate_upsize` assembly measured `70479.096455` mm³ in a bounding box
  of `100.0 x 60.0 x 23.5` mm. Both kept a radial clearance of `0.200 mm` and
  showed no interference.

The expected values those runs are judged against are committed, in
`evals/assemblies/*/expected_edit.toml` and in the `expect/` folder of every
task. The provider call itself is recorded in
[`docs/api_notes/model.md`](docs/api_notes/model.md).

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — the layers, the runner
  contract, the verification layer and the scoring rule.
- [`docs/SECURITY.md`](docs/SECURITY.md) — the build sandbox and the loopback
  viewer server model, and what is explicitly not guaranteed.
- [`docs/adr/README.md`](docs/adr/README.md) — the decision records, one per
  decision.
- [`docs/adr/0016-change-report-and-approval.md`](docs/adr/0016-change-report-and-approval.md)
  — the change report and the approval of an interactive edit.
- [`docs/adr/0017-edit-and-chain-evals.md`](docs/adr/0017-edit-and-chain-evals.md)
  — single-part edit tasks and multi-step chain evaluations.
- [`docs/ENVIRONMENT.md`](docs/ENVIRONMENT.md) — the machine, the tools and the
  CAD installation this repository was verified on.
- [`AGENTS.md`](AGENTS.md) — the rules a coding agent must follow in this
  repository.
