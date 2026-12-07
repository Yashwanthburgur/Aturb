"""Generate a multi-step edit chain from a TOML spec of steps.

The spec names the part and an ordered list of steps. Three kinds of step are
supported:

* a parameter step sets ``params`` and its oracle is derived from the previous
  oracle by updating only the named lines of the ``PARAMS`` block;
* a round-trip step sets ``expect_like`` and inherits the oracle of the state
  it names, so an undo or a revert needs no hand-built diverging oracle;
* a hand-written step sets ``oracle_file`` and copies the supplied part.

Run as a script:

    uv run python tools/make_param_chain.py <seed_part> <spec> <chain_dir> [--skip-expectations]

The exit codes are the ones of the core: 0 when the chain was written, 2 when
the spec, the input or a referenced state is wrong.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tomllib
from pathlib import Path

from aturb.agent.params import (
    ASSIGNMENT_RE,
    PARAM_END,
    PARAM_START,
    extract_params,
)
from aturb.evals.chain_task import load_chain_task
from aturb.workspace.io import atomic_write_text

DEFAULT_DESCRIPTION = "Generated parameter chain."  # starting default
STEP_KINDS = ("params", "expect_like", "oracle_file")


def make_param_chain(
    seed_part: Path,
    spec_path: Path,
    chain_dir: Path,
    *,
    skip_expectations: bool = False,
    config_path: Path | None = None,
) -> list[Path]:
    """Write the chain folder of one spec and return the oracle files.

    The folder has the exact layout of ``evals/chains/``: a ``chain.toml``, a
    ``seed/`` folder and one folder per step with an instruction and an oracle.
    The chain is loaded once at the end, so a spec that produces an invalid
    chain is refused. Unless ``skip_expectations`` is set, the expectation
    files are generated through ``tools/make_chain_expectations.py``.
    """
    seed_part = Path(seed_part)
    spec_path = Path(spec_path)
    chain_dir = Path(chain_dir)
    spec = _load_spec(spec_path)
    seed_dir = chain_dir / "seed"
    seed_dir.mkdir(parents=True, exist_ok=True)
    seed_target = seed_dir / seed_part.name
    shutil.copyfile(seed_part, seed_target)

    oracles: dict[str, Path] = {"seed": seed_target}
    entries: list[str] = []
    written: list[Path] = []
    previous_source = seed_target.read_text(encoding="utf-8")
    for index, step in enumerate(spec["steps"], start=1):
        step_id = f"step_{index:02d}"
        step_dir = chain_dir / step_id
        oracle_dir = step_dir / "oracle"
        oracle_dir.mkdir(parents=True, exist_ok=True)
        (step_dir / "instruction.md").write_text(
            step["instruction"].strip() + "\n", encoding="utf-8")
        target = oracle_dir / seed_part.name
        if step.get("expect_like"):
            reference = step["expect_like"]
            if reference != "seed" and reference not in oracles:
                raise ValueError(
                    f"the step {step_id!r} refers to the unknown or later "
                    f"state {reference!r} in 'expect_like'")
            shutil.copyfile(oracles[reference], target)
            entries.append(
                f'{{step = "{step_id}", expect_like = "{reference}"}}')
        elif step.get("oracle_file"):
            source = (spec_path.parent / step["oracle_file"]).resolve()
            if not source.is_file():
                raise ValueError(
                    f"the oracle file {source} of the step {step_id!r} "
                    "does not exist")
            shutil.copyfile(source, target)
            entries.append(f'"{step_id}"')
        else:
            target.write_text(
                _apply_params(previous_source, step["params"], step_id),
                encoding="utf-8")
            entries.append(f'"{step_id}"')
        oracles[step_id] = target
        previous_source = target.read_text(encoding="utf-8")
        written.append(target)

    _write_chain_toml(chain_dir, spec, seed_part.name, entries)
    load_chain_task(chain_dir)
    if not skip_expectations:
        from make_chain_expectations import make_chain_expectations
        make_chain_expectations(chain_dir, config_path=config_path)
    return written


def _load_spec(spec_path: Path) -> dict:
    """Read and check the spec of one chain."""
    with spec_path.open("rb") as handle:
        raw = tomllib.load(handle)
    if not isinstance(raw.get("part_id"), str) or not raw["part_id"].strip():
        raise ValueError("the spec is missing the key 'part_id'")
    steps = raw.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("the spec key 'steps' must be a non-empty list")
    for index, step in enumerate(steps, start=1):
        _validate_step(step, index)
    return raw


def _validate_step(step: object, index: int) -> None:
    """Check one step of the spec: an instruction and exactly one kind."""
    if not isinstance(step, dict):
        raise ValueError(f"the step {index} of the spec is not a table")
    instruction = step.get("instruction")
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError(f"the step {index} of the spec has no instruction")
    kinds = [key for key in STEP_KINDS if key in step]
    if len(kinds) != 1:
        raise ValueError(
            f"the step {index} of the spec must set exactly one of "
            "'params', 'expect_like', 'oracle_file'")
    unknown = sorted(set(step) - {"instruction", *STEP_KINDS})
    if unknown:
        raise ValueError(
            f"the step {index} of the spec has unknown key(s): {', '.join(unknown)}")


def _apply_params(source: str, params: dict, step_id: str) -> str:
    """Return the source with only the named PARAMS lines updated.

    The named parameters are read through ``extract_params`` and every other
    line of the source is kept byte-identical, so the diff of two consecutive
    oracles touches only the lines of the named parameters.
    """
    if not isinstance(params, dict) or not params:
        raise ValueError(
            f"the step {step_id!r} must name at least one parameter in 'params'")
    entries = {entry.name: entry for entry in extract_params(source)}
    missing = sorted(set(params) - set(entries))
    if missing:
        raise ValueError(
            f"the step {step_id!r} names parameter(s) that are not in the "
            f"PARAMS block: {', '.join(missing)}")
    lines = source.splitlines(keepends=True)
    start = _marker(lines, PARAM_START)
    end = _marker(lines, PARAM_END)
    if start is None or end is None or end < start:
        raise ValueError(
            f"the previous oracle of the step {step_id!r} has no PARAMS block")
    for index in range(start + 1, end):
        lines[index] = _update_line(lines[index], params, entries)
    return "".join(lines)


def _update_line(line: str, params: dict, entries: dict) -> str:
    """Return the line with the value of a named parameter replaced.

    Everything after the old value, including the inline comment and its
    spacing, is preserved. A line that assigns no named parameter is returned
    unchanged.
    """
    if line[:1].isspace():
        return line
    match = ASSIGNMENT_RE.match(line)
    if match is None:
        return line
    name = match.group(1)
    if name not in params:
        return line
    entry = entries[name]
    rhs = match.group(2)
    if not rhs.startswith(entry.value):
        return line
    updated = _value_text(params[name]) + rhs[len(entry.value):]
    return line[:match.start(2)] + updated + ("\n" if line.endswith("\n") else "")


def _value_text(value: object) -> str:
    """Return the source text of one parameter value of the spec."""
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def _marker(lines: list[str], marker: str) -> int | None:
    """Return the index of the marker line, or None when it is absent."""
    for index, line in enumerate(lines):
        if line.strip() == marker:
            return index
    return None


def _write_chain_toml(chain_dir: Path, spec: dict, seed_name: str,
                      entries: list[str]) -> None:
    """Write the chain file of the generated chain."""
    name = spec.get("name") or chain_dir.resolve().name
    description = spec.get("description") or DEFAULT_DESCRIPTION
    lines = [
        f"chain_id = {json.dumps(chain_dir.resolve().name)}",
        f"part_id = {json.dumps(spec['part_id'])}",
        f"name = {json.dumps(name)}",
        f"description = {json.dumps(description)}",
        f"seed_part = \"seed/{seed_name}\"",
        f"steps = [{', '.join(entries)}]",
        "",
    ]
    atomic_write_text(chain_dir / "chain.toml", "\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="make_param_chain",
        description="Generate a multi-step edit chain from a TOML spec.")
    parser.add_argument("seed_part", help="the starting part file")
    parser.add_argument("spec", help="the TOML spec of the steps")
    parser.add_argument("chain_dir", help="the output chain folder")
    parser.add_argument("--skip-expectations", action="store_true",
                        help="do not build the oracles into expectation files")
    parser.add_argument("--config", default=None,
                        help="the configuration file")
    args = parser.parse_args(argv)
    try:
        written = make_param_chain(
            Path(args.seed_part), Path(args.spec), Path(args.chain_dir),
            skip_expectations=args.skip_expectations,
            config_path=Path(args.config) if args.config else None)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
