"""Tests for the render endpoints of the viewer server.

Every test talks to a real server over the loopback address, served in a
background thread and stopped in a finally block. The workspaces are written
by hand, so a render is exact bytes and a manifest declares exactly the views
the test needs.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import threading
from pathlib import Path

from aturb.agent.revisions import (
    RevisionEntry,
    WorkspaceHistory,
    write_history,
)
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace

ACTIVE_BYTES = b"\x89PNG\r\n\x1a\nactive-render"
PENDING_BYTES = b"\x89PNG\r\n\x1a\npending-render"


def _write_manifest(folder: Path, renders: dict[str, bytes] | None,
                    declared: list[str] | None = None) -> None:
    """Write a manifest that declares the given render views.

    A view of ``declared`` is named by the manifest but has no file on disk.
    """
    folder.mkdir(parents=True, exist_ok=True)
    lines = ['status = "ok"', 'part_id = "part0001"', 'stop_reason = "built"']
    names = list(renders) if renders else []
    for name in declared or []:
        if name not in names:
            names.append(name)
    if names:
        lines.append("[renders]")
        for name in names:
            lines.append(f'{name} = "renders/{name}.png"')
    (folder / "result.toml").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    if renders:
        render_dir = folder / "renders"
        render_dir.mkdir(parents=True, exist_ok=True)
        for name, body in renders.items():
            (render_dir / f"{name}.png").write_bytes(body)


def _write_history(root: Path) -> None:
    """Write a history whose r0002 waits for the approval."""
    entries = (
        RevisionEntry(id="r0001", parent="", kind="initial", status="ok",
                      stop_reason="built", instruction="", attempts=1,
                      prompt_version="v1", rel_dir="revisions/r0001"),
        RevisionEntry(id="r0002", parent="r0001", kind="edit", status="pending",
                      stop_reason="built", instruction="make it bigger",
                      attempts=1, prompt_version="v1", rel_dir="revisions/r0002"),
    )
    write_history(root, WorkspaceHistory(active_revision="r0001",
                                         revisions=entries))


def _active_workspace(root: Path) -> Path:
    """Write a plain workspace that declares two renders."""
    _write_manifest(root, {"iso": ACTIVE_BYTES, "sheet": ACTIVE_BYTES})
    return root


def _pending_workspace(root: Path) -> Path:
    """Write a workspace whose r0002 waits for the approval."""
    _write_manifest(root / "revisions" / "r0001",
                    {"iso": ACTIVE_BYTES, "sheet": ACTIVE_BYTES})
    _write_manifest(root / "revisions" / "r0002",
                    {"iso": PENDING_BYTES, "sheet": PENDING_BYTES})
    _write_history(root)
    return root


@contextlib.contextmanager
def _serving(workspace_dir: Path):
    """Serve a workspace over loopback and stop the server afterwards."""
    instance = ViewerServer(load_workspace(workspace_dir), 0)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)


def _get(server: ViewerServer, path: str) -> tuple[int, dict[str, str], bytes]:
    """Answer one GET request; the path is sent as it is written.

    The timeout is generous: the first manifest request loads the measuring
    library, which takes seconds on a cold start.
    """
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=120)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read()
        return response.status, dict(response.getheaders()), body
    finally:
        connection.close()


def test_the_active_render_is_served_as_a_png(tmp_path):
    """A declared view of the active workspace is served as image/png."""
    workspace = _active_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        status, headers, body = _get(server, "/api/renders/sheet")

    assert status == 200
    assert headers["Content-Type"] == "image/png"
    assert body == ACTIVE_BYTES


def test_the_pending_render_is_served_from_the_pending_revision(tmp_path):
    """A declared view of the pending revision comes from its own folder."""
    workspace = _pending_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        status, headers, body = _get(server, "/api/pending/renders/sheet")

    assert status == 200
    assert headers["Content-Type"] == "image/png"
    assert body == PENDING_BYTES


def test_the_active_render_of_a_history_workspace_is_the_active_one(tmp_path):
    """The active endpoint never serves the renders of the pending revision."""
    workspace = _pending_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        status, _, body = _get(server, "/api/renders/sheet")

    assert status == 200
    assert body == ACTIVE_BYTES


def test_an_unknown_view_is_refused(tmp_path):
    """A view the manifest does not declare is never served."""
    workspace = _active_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        status, _, _ = _get(server, "/api/renders/nope")
        pending_status, _, _ = _get(server, "/api/pending/renders/nope")

    assert status == 404
    assert pending_status == 404


def test_a_path_is_never_a_view(tmp_path):
    """A request that names a path is refused, encoded or not."""
    workspace = _active_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        encoded, _, _ = _get(server, "/api/renders/..%2f..%2fetc%2fpasswd")
        plain, _, _ = _get(server, "/api/renders/../../etc/passwd")
        absolute, _, _ = _get(server, "/api/renders/C:%5CWindows%5Cwin.ini")

    assert encoded == 404
    assert plain in (400, 404)
    assert absolute == 404


def test_a_manifest_without_renders_serves_nothing(tmp_path):
    """A legacy manifest has no render and names no view."""
    workspace = tmp_path / "workspace"
    _write_manifest(workspace, None)
    with _serving(workspace) as server:
        status, _, _ = _get(server, "/api/renders/sheet")
        manifest_status, _, body = _get(server, "/api/manifest")

    assert status == 404
    assert manifest_status == 200
    assert json.loads(body)["renders"] == []


def test_a_declared_render_without_a_file_is_refused(tmp_path):
    """A view whose file is gone is not served."""
    workspace = tmp_path / "workspace"
    _write_manifest(workspace, {"iso": ACTIVE_BYTES}, declared=["sheet"])
    with _serving(workspace) as server:
        status, _, _ = _get(server, "/api/renders/sheet")

    assert status == 404


def test_a_workspace_without_a_pending_revision_serves_no_pending_render(
        tmp_path):
    """A plain workspace has no pending revision and no pending render."""
    workspace = _active_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        status, _, _ = _get(server, "/api/pending/renders/sheet")

    assert status == 404


def test_the_manifest_names_the_render_views(tmp_path):
    """The manifest payload lists the views the workspace declares."""
    workspace = _active_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        status, _, body = _get(server, "/api/manifest")

    assert status == 200
    assert json.loads(body)["renders"] == ["iso", "sheet"]


def test_the_history_names_the_render_views_of_the_pending_revision(tmp_path):
    """The history payload lists the views the pending revision declares."""
    workspace = _pending_workspace(tmp_path / "workspace")
    with _serving(workspace) as server:
        status, _, body = _get(server, "/api/history")

    assert status == 200
    payload = json.loads(body)
    assert payload["pending_revision"] == "r0002"
    assert payload["pending_renders"] == ["iso", "sheet"]
