"""The command-line client of the edit, the seed, the approval and the history.

The module registers six subcommands: ``edit``, ``seed``, ``approve``,
``reject``, ``history`` and ``rollback``. The core of the edit and the core of
the seed measure the geometry, so they load the measuring library; the import
of those cores happens inside the command handler and never at the top of this
module, so a plain ``aturb --help`` never starts a CAD.

The exit codes are the ones of the other commands: 0 when the command did what
it was asked, 1 when an edit or a seed did not verify, and 2 for a
configuration, a pack or an input error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aturb.agent.revisions import (
    RevisionError,
    approve_revision,
    load_history,
    reject_revision,
    rollback_revision,
)
from aturb.workspace.paths import PathEscapeError, to_rel

INSTRUCTION_CHARS = 60  # starting default
HISTORY_COMMANDS = ("approve", "reject", "history", "rollback")


def add_edit_parsers(subparsers) -> None:
    """Register the edit, the seed, the approval and the history subcommands."""
    edit = subparsers.add_parser("edit")
    edit.add_argument("workspace")
    edit.add_argument("instruction")
    edit.add_argument("--auto-approve", action="store_true")
    edit.add_argument("--config", default=None)
    seed = subparsers.add_parser("seed")
    seed.add_argument("part_file")
    seed.add_argument("--out", type=Path, required=True)
    seed.add_argument("--part-id", default=None)
    seed.add_argument("--config", type=Path, default=None)
    approve = subparsers.add_parser("approve")
    approve.add_argument("workspace")
    approve.add_argument("revision_id")
    reject = subparsers.add_parser("reject")
    reject.add_argument("workspace")
    reject.add_argument("revision_id")
    history = subparsers.add_parser("history")
    history.add_argument("workspace")
    rollback = subparsers.add_parser("rollback")
    rollback.add_argument("workspace")
    rollback.add_argument("revision_id")


def run_edit_command(
    args: argparse.Namespace,
    cfg: dict,
    packs_root: Path,
    client_factory,
) -> int:
    """Run one edit of a workspace and report what it produced.

    The configuration, the active pack, the runner and the model client are
    resolved here and not at the top of the module, so the command line never
    loads the measuring library before it has to. The edit waits for approval
    unless ``--auto-approve`` was given.
    """
    from aturb.agent.change_report import format_change_report
    from aturb.agent.config import agent_settings
    from aturb.agent.drift import parse_drift_config
    from aturb.agent.edit import edit_part
    from aturb.agent.types import AgentError
    from aturb.config import ConfigError, active_pack, timeout_s
    from aturb.packs import PackError, discover, load_runner

    try:
        settings = agent_settings(cfg)
        name = active_pack(cfg)
        manifests = discover(packs_root)
        if name not in manifests:
            raise PackError(f"unknown pack {name!r}")
        runner = load_runner(name, cfg, packs_root)
        client = client_factory(settings)
        result = edit_part(
            Path(args.workspace), args.instruction, client, runner, settings,
            manifests[name], timeout_s(cfg),
            require_approval=not args.auto_approve,
            drift_config=parse_drift_config(cfg))
    except (AgentError, ConfigError, PackError, RevisionError, OSError,
            ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if result.status == "question":
        print(f"QUESTION: {result.question}")
        return 0
    print(f"revision: {result.revision_id}")
    print(f"status: {result.status}")
    if result.change_report is not None:
        print(format_change_report(result.change_report))
    if result.status == "error":
        print(f"Error: {_error_text(result)}")
    return 0 if result.status in ("ok", "pending") else 1


def run_seed_command(
    args: argparse.Namespace,
    cfg: dict,
    packs_root: Path,
) -> int:
    """Seed a workspace from an existing part file and report what it produced.

    The configuration, the active pack and the runner are resolved here and not
    at the top of the module, so the command line never loads the measuring
    library before it has to. The seed never calls a model.
    """
    from aturb.agent.seed import check_part_id, seed_workspace
    from aturb.config import ConfigError, active_pack, timeout_s
    from aturb.packs import PackError, discover, load_runner

    part_file = Path(args.part_file)
    try:
        part_id = check_part_id(_seed_part_id(args, part_file))
        name = active_pack(cfg)
        manifests = discover(packs_root)
        if name not in manifests:
            raise PackError(f"unknown pack {name!r}")
        runner = load_runner(name, cfg, packs_root)
        result = seed_workspace(
            part_file, Path(args.out), part_id, runner, manifests[name],
            timeout_s(cfg))
    except (ConfigError, PackError, RevisionError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if result.status != "ok":
        print(f"seed failed: {result.error}")
        print(f"build: {result.build_status}")
        if result.failure_kind:
            print(f"failure kind: {result.failure_kind}")
        return 1
    try:
        history = load_history(result.workspace)
    except (RevisionError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"seeded {result.part_id}")
    print(f"workspace: {args.out}")
    print(f"active revision: {history.active_revision}")
    print(f"STEP: {_artifact(result.workspace, result.step_path)}")
    print(f"native: {_artifact(result.workspace, result.native_path)}")
    return 0


def run_history_command(args: argparse.Namespace) -> int:
    """Run the approve, the reject, the history or the rollback command.

    The four commands touch the history of a workspace and nothing else, so
    they need no configuration and no model.
    """
    workspace = Path(args.workspace)
    try:
        if args.command == "approve":
            history = approve_revision(workspace, args.revision_id)
            print(f"approved {args.revision_id}; "
                  f"active revision: {history.active_revision}")
        elif args.command == "reject":
            history = reject_revision(workspace, args.revision_id)
            print(f"rejected {args.revision_id}; "
                  f"active revision: {history.active_revision}")
        elif args.command == "rollback":
            history = rollback_revision(workspace, args.revision_id)
            print(f"rolled back to {history.active_revision}; "
                  f"active revision: {history.active_revision}")
        else:
            history = load_history(workspace)
            for entry in history.revisions:
                print(_history_line(entry, history.active_revision))
    except (RevisionError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def _seed_part_id(args: argparse.Namespace, part_file: Path) -> str:
    """Return the part ID of the request, derived from the file name.

    The part ID is the prefix of the file name before the first underscore, so
    ``plt0001_base_plate.py`` gives ``plt0001``. A file name without an
    underscore gives the whole stem.
    """
    if getattr(args, "part_id", None):
        return str(args.part_id)
    return part_file.stem.split("_", 1)[0]


def _artifact(workspace: Path, path: Path | None) -> str:
    """Return the path of a build artifact relative to the workspace."""
    if path is None:
        return "not produced"
    try:
        return to_rel(workspace, path)
    except (PathEscapeError, OSError, ValueError):
        return path.name


def _history_line(entry, active: str) -> str:
    """Return one line of the history of a workspace."""
    marker = "*" if entry.id == active else " "
    parent = entry.parent or "-"
    return (f"{marker} {entry.id} {parent} {entry.kind} {entry.status} "
            f"{_one_line(entry.instruction)}")


def _one_line(text: str) -> str:
    """Return a text on one line, cut to the length of the history."""
    flat = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return flat[:INSTRUCTION_CHARS]


def _error_text(result) -> str:
    """Return the one line that says why an edit did not verify."""
    from aturb.evals.judge import sanitize_text

    if result.error:
        return sanitize_text(result.error)
    return sanitize_text(result.generate.stop_reason)
