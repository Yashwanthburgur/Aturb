"""Atomic swap of the managed entries of a workspace, with rollback.

The construct endpoint builds a new part in a staging folder and then swaps
the managed entries of the live workspace for the staged ones. The swap is
safe for a reader on Windows: the incoming entries are prepared on the same
volume, the current entries are moved aside (never deleted first), the
incoming entries are moved into place, and only then is the backup removed.
Any failure rolls the workspace back to exactly its previous state, so a
half-swapped or half-deleted workspace is never left behind.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

MANAGED_FILES = ("result.toml", "history.toml", "construct_result.toml",
                 "plan.toml", "trace.jsonl")
MANAGED_DIRS = ("revisions", "project", "renders")

INCOMING_PREFIX = ".aturb-incoming-"
BACKUP_PREFIX = ".aturb-backup-"


def _remove(path: Path) -> None:
    """Delete one file, symbolic link or directory tree."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _move(source: Path, target: Path) -> None:
    """Move one entry into place, replacing any existing target."""
    if target.exists() or target.is_symlink():
        _remove(target)
    os.replace(source, target)


def replace_managed_entries(workspace: Path, staged: Path,
                            managed_files: tuple[str, ...],
                            managed_dirs: tuple[str, ...]) -> None:
    """Swap the managed entries of ``workspace`` for the staged ones.

    The incoming entries are prepared on the same volume, the current entries
    are moved into a sibling backup, the incoming entries are moved into
    place, and the temporary folders are removed only once every new entry is
    in place. Any error rolls the workspace back to its previous state before
    it is re-raised, so the prior workspace is never corrupted or half-deleted.
    """
    workspace = Path(workspace)
    staged = Path(staged)
    names = tuple(managed_files) + tuple(managed_dirs)
    workspace.mkdir(parents=True, exist_ok=True)
    parent = workspace.parent
    parent.mkdir(parents=True, exist_ok=True)
    incoming = Path(tempfile.mkdtemp(prefix=INCOMING_PREFIX, dir=parent))
    backup = Path(tempfile.mkdtemp(prefix=BACKUP_PREFIX, dir=parent))
    placed: list[Path] = []
    try:
        for name in managed_files:
            source = staged / name
            if source.is_file():
                shutil.copy2(source, incoming / name)
        for name in managed_dirs:
            source = staged / name
            if source.is_dir():
                shutil.copytree(source, incoming / name)
        for name in names:
            if name == "trace.jsonl" and not (staged / name).is_file():
                continue
            current = workspace / name
            if current.exists() or current.is_symlink():
                os.replace(current, backup / name)
        for name in names:
            if name == "trace.jsonl" and not (staged / name).is_file():
                continue
            source = incoming / name
            if source.exists():
                _move(source, workspace / name)
                placed.append(workspace / name)
    except BaseException:
        for path in placed:
            _remove(path)
        for name in names:
            if name == "trace.jsonl" and not (staged / name).is_file():
                continue
            saved = backup / name
            if saved.exists() or saved.is_symlink():
                _move(saved, workspace / name)
        raise
    finally:
        shutil.rmtree(incoming, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)
