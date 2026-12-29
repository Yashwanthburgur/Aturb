"""Load a generated workspace safely.

The viewer reads a workspace that another program wrote: a `result.toml`
manifest and the artifacts it declares. Two rules shape this module.

Every declared path is resolved against the workspace root and refused unless
it stays inside it, so `..`, an absolute path and a symbolic link that escapes
the root are all refused.

A manifest from a failed generation is still a manifest. An absent or empty
artifact yields no artifact for that kind and every other field is kept, so
the viewer can show what went wrong instead of showing nothing.

A workspace that keeps a revision history is opened through its active
revision: the history names the revision, the revision holds the manifest and
the artifacts, and the outer folder stays the owner of the history. A plain
workspace is read exactly as it was before.

An assembly workspace is the output folder of one assembly. It holds an
`assembly_result.toml` instead of a `result.toml`, and it declares the
compound STEP file of the assembly. It is read the same way, so the viewer
draws the whole assembly and never one part of it.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from aturb.agent.revisions import RevisionError, active_revision_dir, load_history
from clients.viewer.assembly_api import (
    AssemblyWorkspaceError,
    is_assembly_workspace,
    read_assembly_manifest,
)

DECLARED_ARTIFACT_KINDS = ("part_file", "step_file", "native_file")
HISTORY_FILE_NAME = "history.toml"
MANIFEST_FILE_NAME = "result.toml"


class WorkspaceError(ValueError):
    """Raised when a workspace cannot be read safely."""


class ArtifactMissingError(WorkspaceError):
    """Raised when a declared artifact is not there.

    It is a distinct kind of ``WorkspaceError`` so that the server can answer
    an absent artifact with 404 and a refused path with 400 or 403.
    """


@dataclass(frozen=True)
class LoadedWorkspace:
    """One workspace: its root, its manifest and its declared artifacts.

    The root is the resolved workspace directory. The manifest is the parsed
    `result.toml`, with every field it holds. The artifacts hold one entry per
    declared kind: the verified path inside the root, or None when the
    manifest leaves that kind empty or absent.

    The history root is the outer folder that owns `history.toml`, and the
    active revision is the revision that history names. Both are empty for a
    plain workspace that was never edited, so every caller that builds a
    workspace by hand keeps working unchanged.
    """

    root: Path
    manifest: dict[str, Any]
    artifacts: dict[str, Path | None]
    history_root: Path | None = None
    active_revision: str | None = None
    empty: bool = False

    def __post_init__(self) -> None:
        """Default the history root to the root of the workspace."""
        if self.history_root is None:
            object.__setattr__(self, "history_root", Path(self.root))


def resolve_workspace_path(root: Path, rel_path: str) -> Path:
    """Return the resolved path of a declared path inside the workspace root.

    Raises ``WorkspaceError`` when the path is empty, absolute, holds a `..`
    component, or resolves outside the root through a symbolic link.
    """
    if not isinstance(rel_path, str) or rel_path == "":
        raise WorkspaceError("the declared path is empty")
    if _is_absolute(rel_path):
        raise WorkspaceError(f"the declared path {rel_path!r} is absolute")
    if _has_parent_component(rel_path):
        raise WorkspaceError(
            f"the declared path {rel_path!r} leaves the workspace")
    try:
        resolved_root = Path(root).resolve(strict=True)
    except OSError as exc:
        raise WorkspaceError(
            f"the workspace root {root} cannot be resolved") from exc
    target = (resolved_root / rel_path).resolve(strict=False)
    if target == resolved_root or not target.is_relative_to(resolved_root):
        raise WorkspaceError(
            f"the declared path {rel_path!r} leaves the workspace")
    return target


def load_workspace(workspace_dir: Path, *,
                   allow_empty: bool = False) -> LoadedWorkspace:
    """Read the manifest of a workspace and resolve its declared artifacts.

    A workspace that keeps a `history.toml` is read through the revision the
    history names: the manifest and the artifacts come from that revision and
    the root of the loaded workspace is the revision folder. A plain workspace
    is read exactly as it was before.

    With ``allow_empty`` an existing folder that holds no manifest, no
    assembly manifest and no history loads as an empty workspace instead of
    being refused, so the viewer can boot before the first part is built.

    Raises ``WorkspaceError`` when the directory, the manifest, the history or
    a declared path is missing, malformed or outside the workspace.
    """
    directory = Path(workspace_dir)
    if not directory.exists():
        raise WorkspaceError(f"no workspace directory at {directory}")
    if not directory.is_dir():
        raise WorkspaceError(f"the workspace {directory} is not a directory")
    try:
        root = directory.resolve(strict=True)
    except OSError as exc:
        raise WorkspaceError(
            f"the workspace {directory} cannot be resolved") from exc
    if allow_empty and not _has_workspace_files(root):
        return LoadedWorkspace(
            root=root, manifest={"status": "empty", "empty": True},
            artifacts={kind: None for kind in DECLARED_ARTIFACT_KINDS},
            history_root=root, active_revision=None, empty=True)
    manifest_root, active = _active_revision(root)
    manifest = _read_manifest(manifest_root)
    artifacts = {
        kind: _resolve_declared(manifest_root, manifest.get(kind), kind)
        for kind in DECLARED_ARTIFACT_KINDS
    }
    return LoadedWorkspace(
        root=manifest_root, manifest=manifest, artifacts=artifacts,
        history_root=root, active_revision=active)


def _active_revision(root: Path) -> tuple[Path, str | None]:
    """Return the folder to read and the active revision of a workspace.

    A workspace without a history is read as it stands. A workspace with a
    history is read through the revision the history names, and a history that
    cannot be trusted is refused.
    """
    if not (root / HISTORY_FILE_NAME).is_file():
        return root, None
    try:
        history = load_history(root)
        revision_dir = active_revision_dir(root)
    except RevisionError as exc:
        raise WorkspaceError(
            f"the history of the workspace is not usable: {exc}") from exc
    return revision_dir, history.active_revision


def _has_workspace_files(root: Path) -> bool:
    """True when the folder holds a manifest, an assembly manifest or a history."""
    return ((root / MANIFEST_FILE_NAME).is_file()
            or (root / HISTORY_FILE_NAME).is_file()
            or is_assembly_workspace(root))


def resolve_artifact(workspace: LoadedWorkspace, kind: str) -> Path:
    """Return the path of one declared artifact of a loaded workspace.

    Raises ``WorkspaceError`` for an unknown kind and for a path that leaves
    the workspace, and ``ArtifactMissingError`` when the artifact is not there.
    """
    if kind not in DECLARED_ARTIFACT_KINDS:
        raise WorkspaceError(f"unknown artifact kind {kind!r}")
    target = workspace.artifacts.get(kind)
    if target is None:
        raise ArtifactMissingError(f"the workspace declares no {kind}")
    resolved = target.resolve(strict=False)
    if resolved == workspace.root or not resolved.is_relative_to(workspace.root):
        raise WorkspaceError(f"the declared {kind} leaves the workspace")
    if not resolved.is_file():
        raise ArtifactMissingError(
            f"the declared {kind} is not a file: {resolved}")
    return resolved


def resolve_flat_pattern(workspace: LoadedWorkspace) -> Path:
    """Return the active flat-pattern DXF, or raise a safe workspace error."""
    flat = workspace.manifest.get("flat_pattern")
    if not isinstance(flat, dict) or flat.get("status") != "ok":
        raise ArtifactMissingError(
            "the workspace declares no usable flat pattern")
    dxf = flat.get("dxf")
    if not isinstance(dxf, str) or not dxf:
        raise ArtifactMissingError("the flat pattern declares no DXF")
    target = resolve_workspace_path(workspace.root, dxf)
    if not target.is_file():
        raise ArtifactMissingError("the declared flat-pattern DXF is missing")
    return target


def _read_manifest(folder: Path) -> dict[str, Any]:
    """Read and parse the manifest of a workspace.

    A workspace holds a `result.toml`. An assembly workspace holds an
    `assembly_result.toml` instead, and it is read the same way.
    """
    path = folder / MANIFEST_FILE_NAME
    if not path.is_file():
        if is_assembly_workspace(folder):
            try:
                return read_assembly_manifest(folder)
            except AssemblyWorkspaceError as exc:
                raise WorkspaceError(str(exc)) from exc
        raise WorkspaceError(f"no result.toml in the workspace {folder}")
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise WorkspaceError(
            f"the manifest {path} is malformed: {exc}") from exc
    except OSError as exc:
        raise WorkspaceError(
            f"the manifest {path} cannot be read: {exc}") from exc


def _resolve_declared(root: Path, value: Any, kind: str) -> Path | None:
    """Return the resolved path of one declared artifact, or None when absent."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkspaceError(f"the declared {kind} is not a path")
    if value == "":
        return None
    return resolve_workspace_path(root, value)


def _is_absolute(rel_path: str) -> bool:
    """True when the path is absolute under POSIX, under Windows or locally."""
    if PurePosixPath(rel_path).is_absolute():
        return True
    windows = PureWindowsPath(rel_path)
    if windows.is_absolute() or windows.drive or windows.root:
        return True
    return Path(rel_path).is_absolute()


def _has_parent_component(rel_path: str) -> bool:
    """True when the path holds a `..` component under either separator."""
    if ".." in PurePosixPath(rel_path).parts:
        return True
    return ".." in PureWindowsPath(rel_path).parts
