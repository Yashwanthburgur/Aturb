"""The command-line client of the evaluation of multi-step edit chains.

The module registers one subcommand, ``eval-chains``, that runs a whole set of
edit chains: every chain is seeded once, every step of the chain is edited by
the model and graded against the expectations of that step. The runner of the
chains and the measuring library are imported inside the command handler, so a
plain ``aturb --help`` never starts a CAD.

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
    from aturb.evals.chain_runner import ChainRunRecord

DEFAULT_REPEAT = 1  # starting default
OUTPUT_RATIO_WARN = 0.8  # starting default
CHAIN_TASK_FILE_NAME = "chain.toml"
RESULTS_DIR_NAME = "results"
PASS = "pass"
FAIL = "fail"
ERROR = "error"


def add_eval_chain_parsers(subparsers) -> None:
    """Register the eval-chains subcommand."""
    evaluate = subparsers.add_parser("eval-chains")
    evaluate.add_argument("chains_dir")
    evaluate.add_argument("--results-dir", default=None)
    evaluate.add_argument("--repeat", type=int, default=DEFAULT_REPEAT)
    evaluate.add_argument("--config", default=None)


def run_eval_chains_command(args, cfg, model_client_factory) -> int:
    """Run a set of edit chains and report what every run produced.

    Every chain of the set is read and checked before the first model call: a
    chain whose file cannot be read, a chain whose expectation file is missing
    and a chain whose expectation file is broken all stop the command with the
    exit code 2, and no model is ever called.

    Every chain is then run once per repeat. The results of one run go to the
    results folder, and the results of the repeats go to one folder per repeat.
    One line per run is printed, then a summary of the run, and the spread of
    the score of every chain when the set was run more than once.
    """
    from aturb.agent.config import agent_settings
    from aturb.agent.types import AgentError
    from aturb.config import ConfigError, active_pack, timeout_s
    from aturb.evals.chain_runner import run_chain_task
    from aturb.evals.summary import write_chain_summary
    from aturb.packs import PackError, default_packs_root, discover, load_runner

    repeat = int(args.repeat)
    if repeat < 1:
        print("error: --repeat must be at least 1", file=sys.stderr)
        return 2
    chains_dir = Path(args.chains_dir).resolve()
    try:
        chains = _load_chains(chains_dir)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not chains:
        print(
            f"error: the chain set {chains_dir} holds no chain", file=sys.stderr)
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
    results_dir = _results_dir(args, chains_dir)
    records: list[ChainRunRecord] = []
    run_records: list[tuple[int, ChainRunRecord]] = []
    for index in range(1, repeat + 1):
        target = results_dir if repeat == 1 else results_dir / \
            f"run_{index:02d}"
        for chain in chains:
            record = run_chain_task(chain, target, client, runner, settings,
                                    manifests[name], timeout)
            records.append(record)
            run_records.append((index, record))
            print(_run_line(record, index))
    write_chain_summary(results_dir, run_records, repeat)
    print(_summary(records))
    if repeat > 1:
        _print_spread(records)
    return 0 if all(record.passed for record in records) else 1


def _load_chains(chains_dir: Path) -> list:
    """Return the edit chains of the set, sorted by name.

    Every chain file and every expectation file of the set is read here, so a
    broken chain is found before the first model call.
    """
    from aturb.evals.chain_task import load_chain_task
    from aturb.evals.edit_grade import load_expected_edit

    if not chains_dir.is_dir():
        raise ValueError(f"the chain set {chains_dir} is not a folder")
    folders = sorted(
        (path for path in chains_dir.iterdir()
         if path.is_dir() and (path / CHAIN_TASK_FILE_NAME).is_file()),
        key=lambda path: path.name)
    chains = []
    for folder in folders:
        chain = load_chain_task(folder)
        for step in chain.steps:
            load_expected_edit(step.expected_file)
        chains.append(chain)
    return chains


def _results_dir(args, chains_dir: Path) -> Path:
    """Return the folder the results of the run are written to."""
    if args.results_dir:
        return Path(args.results_dir).resolve()
    return chains_dir.parent / RESULTS_DIR_NAME


def _run_line(record: ChainRunRecord, index: int) -> str:
    """Return the one line of one run."""
    line = (f"run {index:02d} chain {record.chain_id} {record.status} "
            f"steps={record.steps_passed}/{record.total_steps} "
            f"score={record.score:.3f}")
    if record.first_failed_step:
        line += f" first_fail={record.first_failed_step}"
    tokens = record.input_tokens + record.output_tokens
    return (f"{line} attempts={record.attempts} tokens={tokens} "
            f"cost={record.cost_usd:.4f}")


def _summary(records: list[ChainRunRecord]) -> str:
    """Return the summary line of the run.

    The line also reports how many steps came close to the output token cap
    and the largest part source the run produced, so an answer that grows out
    of control is visible without opening the per-step records.
    """
    passed = sum(1 for record in records if record.status == PASS)
    failed = sum(1 for record in records if record.status == FAIL)
    errored = sum(1 for record in records if record.status == ERROR)
    score = statistics.fmean(
        record.score for record in records) if records else 0.0
    tokens = sum(record.input_tokens + record.output_tokens
                 for record in records)
    cost = sum(record.cost_usd for record in records)
    steps = [step for record in records for step in record.steps]
    warned = sum(1 for step in steps
                 if step.output_tokens_ratio > OUTPUT_RATIO_WARN)
    max_lines = max((step.source_lines for step in steps), default=0)
    return (f"summary chains={len(records)} passed={passed} failed={failed} "
            f"errored={errored} score={score:.3f} tokens={tokens} "
            f"cost={cost:.4f} output_ratio_warn={warned} "
            f"max_source_lines={max_lines}")


def _print_spread(records: list[ChainRunRecord]) -> None:
    """Print the spread of the score of every chain over the repeats."""
    scores: dict[str, list[float]] = {}
    for record in records:
        scores.setdefault(record.chain_id, []).append(record.score)
    for chain_id in sorted(scores):
        values = sorted(scores[chain_id])
        print(f"spread {chain_id} min={values[0]:.3f} "
              f"median={statistics.median(values):.3f} max={values[-1]:.3f}")
