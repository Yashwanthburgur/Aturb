"""Generate the expected values of every step of one multi-step edit chain.

The oracle part of a step is the hand-edited reference answer after that step.
This tool builds every oracle through the active pack, measures the exported
STEP and writes the expectation file of the step, so the expectations are never
written by hand.

The parameters of a step are compared with the part that came before it: the
seed part for the first step and the oracle of the previous step for every
later one. A step that changes nothing is therefore a step that changes nothing,
even when an earlier step changed the same parameter.

Run as a script:

    uv run python tools/make_chain_expectations.py <chain_dir> [--config PATH]

The exit codes are the ones of the core: 0 when every file was written, 1 when
an oracle could not be built or verified, and 2 when the chain, the
configuration or the input is wrong.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import tomllib
from pathlib import Path

from aturb.agent.seed import seed_workspace
from aturb.config import ConfigError, active_pack, load_config, timeout_s
from aturb.evals.chain_task import ChainStep, ChainTask, load_chain_task
from aturb.evals.edit_expect import (
    format_expected_edit_toml,
    measure_expected,
    param_expectations,
)
from aturb.packs import PackError, default_packs_root, discover, load_runner
from aturb.workspace.io import atomic_write_text

CHAIN_GENERATED_HEADER = (
    "# GENERATED from oracle/ by tools/make_chain_expectations.py "
    "— do not edit by hand"
)

ORACLE_DIR_NAME = "oracle"


def make_chain_expectations(
    chain_dir: Path,
    *,
    config_path: Path | None = None,
) -> list[Path]:
    """Write the expectation file of every step of one chain and return them.

    Every oracle of the chain is located before anything is built, so a chain
    with a missing oracle never leaves a half-written chain behind. Each oracle
    is built through the active pack in a temporary folder, the exported STEP is
    measured and the parameter blocks of the preceding part and of the oracle
    are compared. The file of a step is written only when the build and the
    measurement succeeded, so a broken oracle never leaves a broken expectation
    file behind.
    """
    chain = load_chain_task(Path(chain_dir))
    oracles = _oracles(chain)
    cfg = load_config(config_path)
    name = active_pack(cfg)
    packs_root = default_packs_root()
    manifests = discover(packs_root)
    if name not in manifests:
        raise PackError(f"unknown pack {name!r}")
    runner = load_runner(name, cfg, packs_root)
    written: list[Path] = []
    prev_source = chain.seed_part.read_text(encoding="utf-8")
    for step in chain.steps:
        oracle_file = oracles[step.step_id]
        with tempfile.TemporaryDirectory() as temp_dir:
            result = seed_workspace(
                oracle_file, Path(temp_dir), chain.part_id, runner,
                manifests[name], timeout_s(cfg))
            if result.status != "ok" or result.step_path is None:
                raise RuntimeError(_build_error(step, result))
            try:
                measured = measure_expected(result.step_path)
            except Exception as exc:
                raise RuntimeError(
                    f"the oracle STEP of the step {step.step_id!r} could not "
                    f"be measured: {exc}") from exc
        oracle_source = oracle_file.read_text(encoding="utf-8")
        changed, unchanged = param_expectations(prev_source, oracle_source)
        text = format_expected_edit_toml(
            chain.part_id, measured, changed, unchanged,
            header=CHAIN_GENERATED_HEADER)
        tomllib.loads(text)
        atomic_write_text(step.expected_file, text)
        written.append(step.expected_file)
        prev_source = oracle_source
    return written


def _oracles(chain: ChainTask) -> dict[str, Path]:
    """Return the oracle part file of every step, keyed by step ID.

    The seed part is the oracle of the state named ``seed``. A step that sets
    ``expect_like`` inherits the oracle of the state it names, so a round trip
    never needs a hand-built diverging oracle. A copy of that oracle in the
    step's own ``oracle/`` folder must match it exactly.
    """
    oracles: dict[str, Path] = {"seed": chain.seed_part}
    for step in chain.steps:
        oracles[step.step_id] = _step_oracle(chain, step, oracles)
    return oracles


def _step_oracle(chain: ChainTask, step: ChainStep,
                 oracles: dict[str, Path]) -> Path:
    """Return the oracle of one step, resolving an expect_like reference."""
    if not step.expect_like:
        return _oracle_file(chain, step)
    referenced = oracles[step.expect_like]
    if (step.step_dir / ORACLE_DIR_NAME).is_dir():
        own = _oracle_file(chain, step)
        if own.read_bytes() != referenced.read_bytes():
            raise ValueError(
                f"the oracle of the step {step.step_id!r} does not match the "
                f"state {step.expect_like!r} it refers to")
    return referenced


def _oracle_file(chain: ChainTask, step: ChainStep) -> Path:
    """Return the oracle part file of one step of a chain.

    The file with the same name as the starting part is preferred. When it is
    not there, the oracle folder must hold exactly one file.
    """
    oracle_dir = step.step_dir / ORACLE_DIR_NAME
    preferred = oracle_dir / chain.seed_part.name
    if preferred.is_file():
        return preferred
    if not oracle_dir.is_dir():
        raise ValueError(
            f"the oracle/ folder {oracle_dir} of the step {step.step_id!r} "
            "does not exist")
    files = sorted(path for path in oracle_dir.iterdir() if path.is_file())
    if len(files) == 1:
        return files[0]
    raise ValueError(
        f"the oracle/ folder {oracle_dir} of the step {step.step_id!r} must "
        f"hold exactly one part file, but it holds {len(files)}")


def _build_error(step: ChainStep, result) -> str:
    """Return the error text of a failed oracle build of one step."""
    parts = [f"the oracle build of the step {step.step_id!r} failed: "
             f"{result.error or 'no error text'}"]
    if result.build_status:
        parts.append(f"build status: {result.build_status}")
    if result.failure_kind:
        parts.append(f"failure kind: {result.failure_kind}")
    return "; ".join(parts)


def main(argv: list[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="make_chain_expectations",
        description="Generate the expected values of every step of one chain.")
    parser.add_argument("chain_dir", help="the folder of the edit chain")
    parser.add_argument("--config", default=None,
                        help="the configuration file")
    args = parser.parse_args(argv)
    config_path = Path(args.config) if args.config else None
    try:
        written = make_chain_expectations(
            Path(args.chain_dir), config_path=config_path)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (ConfigError, PackError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
