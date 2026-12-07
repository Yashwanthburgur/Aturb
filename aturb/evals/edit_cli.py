"""The command-line client of the evaluation of single-part edit tasks.

The module registers one subcommand, ``eval-edits``, that runs a whole set of
edit tasks: every task is seeded, edited by the model and graded against its
expectations. The runner of the tasks and the measuring library are imported
inside the command handler, so a plain ``aturb --help`` never starts a CAD.

The exit codes are the ones of the other commands: 0 when every run passed, 1
when a run failed or errored, and 2 for a configuration, a pack or an input
error.
"""

from __future__ import annotations

import statistics
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aturb.evals.edit_runner import EditRunRecord

DEFAULT_REPEAT = 1  # starting default
EDIT_TASK_FILE_NAME = "edit_task.toml"
EXPECTED_EDIT_FILE_NAME = "expected_edit.toml"
RESULTS_DIR_NAME = "results"
PASS = "pass"
FAIL = "fail"
ERROR = "error"


def add_eval_edit_parsers(subparsers) -> None:
    """Register the eval-edits subcommand."""
    evaluate = subparsers.add_parser("eval-edits")
    evaluate.add_argument("edits_dir")
    evaluate.add_argument("--results-dir", default=None)
    evaluate.add_argument("--repeat", type=int, default=DEFAULT_REPEAT)
    evaluate.add_argument("--config", default=None)


def run_eval_edits_command(args, cfg, model_client_factory) -> int:
    """Run a set of edit tasks and report what every run produced.

    Every task of the set is read and checked before the first model call: a
    task whose file cannot be read, a task whose expectation file is missing
    and a task whose expectation file is broken all stop the command with the
    exit code 2, and no model is ever called.

    Every task is then run once per repeat. The results of one run go to the
    results folder, and the results of the repeats go to one folder per repeat.
    One line per run is printed, then a summary of the run, and the spread of
    the score of every task when the set was run more than once.
    """
    from aturb.agent.config import agent_settings
    from aturb.agent.types import AgentError
    from aturb.config import ConfigError, active_pack, timeout_s
    from aturb.evals.edit_runner import run_edit_task
    from aturb.evals.summary import write_edit_summary
    from aturb.packs import PackError, default_packs_root, discover, load_runner

    repeat = int(args.repeat)
    if repeat < 1:
        print("error: --repeat must be at least 1", file=sys.stderr)
        return 2
    edits_dir = Path(args.edits_dir).resolve()
    try:
        tasks = _load_tasks(edits_dir)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not tasks:
        print(
            f"error: the edit set {edits_dir} holds no task", file=sys.stderr)
        return 2
    try:
        settings = agent_settings(cfg)
        settings["render_views"] = False
        name = active_pack(cfg)
        packs_root = default_packs_root()
        manifests = discover(packs_root)
        if name not in manifests:
            raise PackError(f"unknown pack {name!r}")
        runner = load_runner(name, cfg, packs_root)
        client = model_client_factory(settings)
        timeout = timeout_s(cfg)
    except (AgentError, ConfigError, PackError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    results_dir = _results_dir(args, edits_dir)
    records: list[EditRunRecord] = []
    run_records: list[tuple[int, EditRunRecord]] = []
    for index in range(1, repeat + 1):
        target = results_dir if repeat == 1 else results_dir / \
            f"run_{index:02d}"
        for task in tasks:
            record = run_edit_task(task, target, client, runner, settings,
                                   manifests[name], timeout)
            records.append(record)
            run_records.append((index, record))
            print(_run_line(record, index))
    write_edit_summary(results_dir, run_records, repeat)
    print(_summary(records))
    if repeat > 1:
        _print_spread(records)
    return 0 if all(record.passed for record in records) else 1


def _load_tasks(edits_dir: Path) -> list:
    """Return the edit tasks of the set, sorted by name.

    Every task file and every expectation file of the set is read here, so a
    broken task is found before the first model call.
    """
    from aturb.evals.edit_grade import load_expected_edit
    from aturb.evals.edit_task import load_edit_task

    folders = sorted(
        (path for path in edits_dir.iterdir()
         if path.is_dir() and (path / EDIT_TASK_FILE_NAME).is_file()),
        key=lambda path: path.name)
    tasks = []
    for folder in folders:
        tasks.append(load_edit_task(folder))
        load_expected_edit(folder / EXPECTED_EDIT_FILE_NAME)
    return tasks


def _results_dir(args, edits_dir: Path) -> Path:
    """Return the folder the results of the run are written to."""
    if args.results_dir:
        return Path(args.results_dir).resolve()
    return edits_dir.parent / RESULTS_DIR_NAME


def _run_line(record: EditRunRecord, index: int) -> str:
    """Return the one line of one run."""
    return (f"run {index:02d} task {record.task_id} {record.status} "
            f"score={record.score}")


def _summary(records: list[EditRunRecord]) -> str:
    """Return the summary line of the run."""
    passed = sum(1 for record in records if record.status == PASS)
    failed = sum(1 for record in records if record.status == FAIL)
    errored = sum(1 for record in records if record.status == ERROR)
    score = statistics.fmean(
        record.score for record in records) if records else 0.0
    return (f"summary tasks={len(records)} passed={passed} failed={failed} "
            f"errored={errored} score={score}")


def _print_spread(records: list[EditRunRecord]) -> None:
    """Print the spread of the score of every task over the repeats."""
    scores: dict[str, list[float]] = {}
    for record in records:
        scores.setdefault(record.task_id, []).append(record.score)
    for task_id in sorted(scores):
        values = sorted(scores[task_id])
        print(f"spread {task_id} min={values[0]} "
              f"median={statistics.median(values)} max={values[-1]}")
