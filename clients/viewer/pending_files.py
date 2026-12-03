"""Resolve the declared artifacts of the pending revision of a workspace.

The pending revision is the one that waits for approval. Its artifacts are
served by the viewer so the browser can preview the candidate before the
user approves or rejects it. The resolution mirrors the active-revision
artifact resolution: the manifest of the pending revision names the relative
path of each artifact, and the path is resolved inside the revision folder.
"""

from __future__ import annotations

from pathlib import Path

from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    RevisionError,
    load_history,
    pending_revision,
    read_manifest,
)
from aturb.workspace.paths import PathEscapeError, resolve_inside
from clients.viewer.workspace import DECLARED_ARTIFACT_KINDS


def resolve_pending_artifact(workspace_dir: Path, kind: str) -> tuple[int, Path | str]:
    """Return the path of one declared artifact of the pending revision.

    Returns ``(200, path)`` on success, or ``(404, message)`` when there is no
    pending revision, the kind is unknown, or the artifact is missing.
    """
    if kind not in DECLARED_ARTIFACT_KINDS:
        return (404, f"unknown artifact kind: {kind}")
    try:
        history = load_history(workspace_dir)
        entry = pending_revision(history)
    except RevisionError:
        return (404, "no pending revision")
    if entry is None:
        return (404, "no pending revision")
    try:
        rev_dir = resolve_inside(workspace_dir, entry.rel_dir)
    except (PathEscapeError, ValueError):
        return (404, f"pending artifact not available: {kind}")
    try:
        manifest = read_manifest(rev_dir / MANIFEST_FILE_NAME)
    except (RevisionError, OSError):
        return (404, f"pending artifact not available: {kind}")
    rel_path = manifest.get(kind)
    if not isinstance(rel_path, str) or not rel_path.strip():
        return (404, f"pending artifact not available: {kind}")
    try:
        resolved = resolve_inside(rev_dir, rel_path)
    except (PathEscapeError, ValueError):
        return (404, f"pending artifact not available: {kind}")
    if not resolved.is_file():
        return (404, f"pending artifact not available: {kind}")
    return (200, resolved)
