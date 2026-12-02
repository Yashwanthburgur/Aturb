# Evaluation tasks

A task set is a folder of task folders. Each task folder holds one task: the
task file that names it, the answer file that says what a correct build looks
like, and the project folder that holds the candidate part.

## Layout

```text
evals/
  tasks/
    plate_2holes/
      task.toml
      answer.toml
      project/
        parts/          the candidate part file
        requirements/   the engineering prompt
        expect/         the expected values the checks read
        out/            build artifacts, written by the runner
  results/
    2026-11-20_101500.toml
```

Every immediate subfolder of `tasks/` is one task. The folder name is the task
ID, and the task file has to repeat it.

## task.toml — four keys

| key           | meaning                                             |
| ------------- | --------------------------------------------------- |
| `task_id`     | the name of the task; it must equal the folder name |
| `part_id`     | the part the task builds; a plain token             |
| `name`        | a short human-readable title                        |
| `description` | a human-readable summary of the task                |

The task ID and the part ID are two different things. The task ID names the
task inside the set; the part ID names the part inside the project. They are
allowed to differ, and in the committed task they do: the task is
`plate_2holes` and the part is `plt0001`. A missing key, an unknown key, a
`task_id` that differs from the folder name, or a `part_id` that is not a plain
token makes the task malformed. The loader is
[`load_task()`](../aturb/evals/task.py:45).

## answer.toml — five keys

| key               | meaning                                                                            |
| ----------------- | ---------------------------------------------------------------------------------- |
| `task_id`         | the task the answer belongs to; it must match `task.toml`                          |
| `part_id`         | the part the answer belongs to; it must match `task.toml`                          |
| `expect_file`     | the expectation file, relative to the task project and inside its `expect/` folder |
| `required_checks` | the names of the checks that must pass                                             |
| `max_score`       | the score a fully correct answer earns                                             |

The answer file has exactly these five keys. A missing key or an unknown key
makes the answer malformed. The answer file stays outside the candidate
project and is never handed to the runner: the runner only ever sees the build
request of the runner contract. The loader is
[`load_answer()`](../aturb/evals/answer.py:53).

## The result record

One task gives one result, and a result holds exactly five fields:

| field     | meaning                                           |
| --------- | ------------------------------------------------- |
| `task_id` | the task the result belongs to                    |
| `part_id` | the part the task builds                          |
| `status`  | `ok`, `failed` or `error`                         |
| `score`   | the score of the task, from 0.0 up to `max_score` |
| `error`   | why the task did not pass; empty for `ok`         |

`ok` means the build succeeded and every required check passed. `failed` means
the build succeeded but at least one required check did not pass. `error` means
the task could not be judged at all: a malformed task or answer, a failed
build, or a STEP file that could not be read. The type is
[`TaskResult`](../aturb/evals/result.py:30).

The score of a task is

```text
max_score * passed_required_checks / total_required_checks
```

Only the checks named in `required_checks` count. A required check that the
results do not hold counts as failed, and a check that is not required is
ignored. The rule lives in [`score_task()`](../aturb/evals/scoring.py:25).

## Running a task set

```text
aturb eval <tasks_dir> [--config PATH] [--results-dir DIR]
```

The command loads the active pack the same way `aturb build` does, builds and
scores every task folder of the set, writes the results to a dated file and
prints one line per task:

```text
task plate_2holes ok score=1.0
summary tasks=1 passed=1 failed=0 errored=0 score=1.0
```

A task that is `failed` or `error` prints its error text on the next line. The
exit code is `0` when every task is `ok`, `1` when any task is `failed` or
`error`, and `2` for a configuration or pack error.

## The dated result file

The results of a run are written to one TOML file in the results folder, named
after the date and the time of the run:

```text
evals/results/<YYYY-MM-DD>_<HHMMSS>.toml
```

The results folder is the `results/` folder next to the tasks folder, unless
`--results-dir` names another one. The file holds one `[[results]]` record per
task, in the order of the tasks, and every record holds exactly the five fields
of a result:

```toml
[[results]]
task_id = "plate_2holes"
part_id = "plt0001"
status = "ok"
score = 1.0
error = ""
```

A later run writes a new file, so two runs can be compared. The writer is
[`write_results()`](../aturb/evals/report.py:36) and the reader is
[`read_results()`](../aturb/evals/report.py:55).

## Single-part edit tasks

An edit task is a folder of one single part that has to be changed. The folder
holds the starting part, the instruction that says what to change, and the
expected values of the finished part. The expected values stay outside the
folder the agent works in, so the agent cannot read the answer.

### Layout

```text
evals/
  edits/
    <task_id>/
      edit_task.toml
      instruction.md
      seed/
        <part file>
      oracle/
        <part file>
      expected_edit.toml
```

Every immediate subfolder of `edits/` is one edit task. The folder name is the
task ID, and the task file has to repeat it.

### edit_task.toml — six keys

| key                | meaning                                             |
| ------------------ | --------------------------------------------------- |
| `task_id`          | the name of the task; it must equal the folder name |
| `part_id`          | the part the task edits; a plain token              |
| `name`             | a short human-readable title                        |
| `description`      | a human-readable summary of the task                |
| `seed_part`        | the starting part file, relative to the task folder |
| `instruction_file` | the instruction file, relative to the task folder   |

The task file has exactly these six keys. A missing key, an unknown key, a
value that is not a non-empty text, a `task_id` that differs from the folder
name, or a path that is not a relative path to an existing file inside the
task folder makes the task malformed. The loader is
[`load_edit_task()`](../aturb/evals/edit_task.py:52).

### The other files of the folder

| file                 | meaning                                                                          |
| -------------------- | -------------------------------------------------------------------------------- |
| `instruction.md`     | the plain-language edit instruction                                              |
| `seed/<part file>`   | the starting part, copied from a verified task part                              |
| `oracle/<part file>` | the hand-edited reference answer, used only to generate the expectations offline |
| `expected_edit.toml` | the expected values of the finished part                                         |

### expected_edit.toml — the expected values

| key                 | meaning                                            |
| ------------------- | -------------------------------------------------- |
| `part_id`           | the part the expectations belong to                |
| `volume_mm3`        | the volume of the edited part                      |
| `bbox_size_mm`      | the size of the bounding box of the edited part    |
| `hole_count`        | the number of holes of the edited part             |
| `hole_diameters_mm` | the diameters of the holes, sorted                 |
| `face_types`        | a table of the face counts by surface type         |
| `changed_params`    | a table of the changed parameters, `name -> value` |
| `unchanged_params`  | the list of the parameters that did not change     |

The expectations are generated from the `oracle/` folder by
`tools/make_edit_expectations.py` (T16.06), so they are never written by hand.

### The agent never reads the answer

The agent reads the instruction and the starting part. It never reads
`expected_edit.toml` and it never reads `oracle/`: the evaluator is the only
reader of the expected values, so the repair feedback cannot leak the answer.

## Multi-step edit chains

A chain is a folder of one part that has to be changed in several ordered
steps. Every step has its own instruction and its own expected values, and the
expected values of a step are measured against the part that came before it.

### Layout

```text
evals/
  chains/
    <chain_id>/
      chain.toml
      seed/
        <part file>
      step_01/
        instruction.md
        oracle/
          <part file>
        expected_edit.toml
      step_02/
        instruction.md
        oracle/
          <part file>
        expected_edit.toml
```

Every immediate subfolder of `chains/` is one chain. The folder name is the
chain ID, and the chain file has to repeat it.

### chain.toml — six keys

| key           | meaning                                                |
| ------------- | ------------------------------------------------------ |
| `chain_id`    | the name of the chain; it must equal the folder name   |
| `part_id`     | the part the chain edits; a plain token                |
| `name`        | a short human-readable title                           |
| `description` | a human-readable summary of the chain                  |
| `seed_part`   | the starting part file, relative to the chain folder   |
| `steps`       | the ordered step folders, relative to the chain folder |

The chain file has exactly these six keys. A missing key, an unknown key, a
value that is not a non-empty text, a `chain_id` that differs from the folder
name, a `seed_part` that is not a relative path to an existing file inside the
chain folder, or a `steps` list that is empty, holds a duplicate, or names a
folder that is not inside the chain folder makes the chain malformed. The
loader is [`load_chain_task()`](../aturb/evals/chain_task.py:55).

### The files of a chain

| file                           | meaning                                             |
| ------------------------------ | --------------------------------------------------- |
| `seed/<part file>`             | the starting part, copied from a verified task part |
| `<step_id>/instruction.md`     | the plain-language edit instruction of that step    |
| `<step_id>/oracle/<part file>` | the hand-edited reference part after steps 1 to i   |
| `<step_id>/expected_edit.toml` | the expected values of the part after that step     |

The expectation file of a step is generated from the `oracle/` folder of that
step against the part that came before it: the seed part for the first step and
the oracle of the previous step for every later one. The generator is
`tools/make_chain_expectations.py` (T16.16), so the expectations are never
written by hand. The file holds the same keys as the expectation file of a
single-part edit task.

### The agent never reads the answer

The agent reads the instruction of a step and the part it starts from. It never
reads `expected_edit.toml` and it never reads any `oracle/` folder: the
evaluator is the only reader of the expected values, so the repair feedback
cannot leak the answer.
