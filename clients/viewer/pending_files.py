"""Resolve the declared artifacts and renders of a workspace and its pending revision.

The pending revision is the one that waits for approval. Its artifacts are
served by the viewer so the browser can preview the candidate before the
user approves or rejects it. The resolution mirrors the active-revision
artifact resolution: the manifest of the pending revision names the relative
path of each artifact, and the path is resolved inside the revision folder.

A render is a declared view of the manifest's ``[renders]`` table: the view
name is the key, the value is a path relative to the manifest's folder. The
view is never a path itself, so a request can never name a file directly.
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


def render_names(manifest: dict) -> list[str]:
    """Return the sorted render view names declared by a manifest.

    The ``[renders]`` table maps a view name to a path relative to the
    manifest's folder. A manifest without the table, or with a malformed
    one, yields an empty list.
    """
    renders = manifest.get("renders") if isinstance(manifest, dict) else None
    if not isinstance(renders, dict):
        return []
    return sorted(str(name) for name in renders)


def _safe_view(view: str) -> bool:
    """True when the view name is a plain token, never a path."""
    if not isinstance(view, str):
        return False
    view = view.strip()
    if not view:
        return False
    return "/" not in view and "\\" not in view and ".." not in view


def resolve_render(manifest: dict, base_dir: Path,
                   view: str) -> tuple[int, Path | str]:
    """Return the path of one declared render of a manifest.

    The view is looked up as a key of the manifest's ``[renders]`` table;
    the declared path is resolved inside ``base_dir``. Returns ``(200, path)``
    on success, or ``(404, message)`` otherwise.
    """
    if not _safe_view(view):
        return (404, f"unknown render view: {view}")
    renders = manifest.get("renders") if isinstance(manifest, dict) else None
    if not isinstance(renders, dict):
        return (404, "no renders declared")
    rel_path = renders.get(view)
    if not isinstance(rel_path, str) or not rel_path.strip():
        return (404, f"unknown render view: {view}")
    try:
        resolved = resolve_inside(base_dir, rel_path)
    except (PathEscapeError, ValueError):
        return (404, f"render not available: {view}")
    if not resolved.is_file():
        return (404, f"render not available: {view}")
    return (200, resolved)


def resolve_pending_render(workspace_dir: Path,
                           view: str) -> tuple[int, Path | str]:
    """Return the path of one declared render of the pending revision.

    Returns ``(200, path)`` on success, or ``(404, message)`` when there is
    no pending revision, the view is unknown, or the file is missing.
    """
    if not _safe_view(view):
        return (404, f"unknown render view: {view}")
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
        return (404, f"pending render not available: {view}")
    try:
        manifest = read_manifest(rev_dir / MANIFEST_FILE_NAME)
    except (RevisionError, OSError):
        return (404, f"pending render not available: {view}")
    return resolve_render(manifest, rev_dir, view)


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
