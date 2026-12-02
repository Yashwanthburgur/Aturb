"""The command-line client of the edit, the approval and the revision history.

The module registers five subcommands: ``edit``, ``approve``, ``reject``,
``history`` and ``rollback``. The core of the edit measures the geometry, so it
loads the measuring library; the import of that core happens inside the command
handler and never at the top of this module, so a plain ``aturb --help`` never
starts a CAD.

The exit codes are the ones of the other commands: 0 when the command did what
it was asked, 1 when an edit did not verify, and 2 for a configuration, a pack
or an input error.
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

INSTRUCTION_CHARS = 60  # starting default
HISTORY_COMMANDS = ("approve", "reject", "history", "rollback")


def add_edit_parsers(subparsers) -> None:
    """Register the edit, the approval and the history subcommands."""
    edit = subparsers.add_parser("edit")
    edit.add_argument("workspace")
    edit.add_argument("instruction")
    edit.add_argument("--auto-approve", action="store_true")
    edit.add_argument("--config", default=None)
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
            require_approval=not args.auto_approve)
    except (AgentError, ConfigError, PackError, RevisionError, OSError,
            ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"revision: {result.revision_id}")
    print(f"status: {result.status}")
    if result.change_report is not None:
        print(format_change_report(result.change_report))
    if result.status == "error":
        print(f"Error: {_error_text(result)}")
    return 0 if result.status in ("ok", "pending") else 1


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
