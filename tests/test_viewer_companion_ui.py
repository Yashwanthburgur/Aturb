"""Offline tests for the Phase 27 browser viewer companion UI (P27-02/03).

Every test talks to a real loopback server serving the bundled static assets.
No test leaves the machine, needs FreeCAD or calls a provider.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import re
from pathlib import Path

from clients.viewer.server import create_server, serve_in_thread
from clients.viewer.workspace import load_workspace

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC = REPO_ROOT / "clients" / "viewer" / "static"


def _write_workspace(root: Path) -> Path:
    """Write a minimal populated workspace and return its folder."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n',
        encoding="utf-8",
    )
    return root


@contextlib.contextmanager
def _serving(workspace):
    """Serve one workspace over loopback and stop the server afterwards."""
    server = create_server(workspace, port=0)
    thread = serve_in_thread(server)
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(server, path: str) -> tuple[int, dict[str, str], bytes]:
    """Answer one GET request against the live server."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=30
    )
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def _script_refs(html: str) -> list[str]:
    """Return every script src the page references."""
    return re.findall(r'<script src="(/[^"]+)"></script>', html)


def _stylesheet_refs(html: str) -> list[str]:
    """Return every stylesheet the page references."""
    return re.findall(r'<link rel="stylesheet" href="(/[^"]+)"', html)


def test_every_referenced_asset_is_served(tmp_path):
    """Every script and stylesheet of the page answers 200 from the server."""
    with _serving(load_workspace(_write_workspace(tmp_path / "open"))) as server:
        status, _, body = _get(server, "/")
        assert status == 200
        html = body.decode("utf-8")
        refs = _script_refs(html) + _stylesheet_refs(html)
        assert refs, "the page must reference its assets"
        for ref in refs:
            code, headers, _ = _get(server, ref)
            assert code == 200, ref
            assert headers["Content-Type"], ref


def test_the_page_keeps_its_tabs_and_gains_the_companion_panels(tmp_path):
    """The 3-tab layout and canvas stay, and the new companion ids exist."""
    with _serving(load_workspace(_write_workspace(tmp_path / "open"))) as server:
        status, _, body = _get(server, "/")
    html = body.decode("utf-8")
    assert status == 200
    for marker in (
        'data-tab="work"',
        'data-tab="drawing"',
        'data-tab="inspect"',
        'id="viewport-canvas"',
        'id="job-bar"',
        'id="job-cancel"',
        'id="drawing-compare-panel"',
        'id="compare-drawing-img"',
        'id="compare-render-img"',
        'id="report-actions"',
    ):
        assert marker in html, marker


def test_jobs_js_is_served_and_wired(tmp_path):
    """jobs.js is served as JavaScript and names the job endpoints and label."""
    with _serving(load_workspace(_write_workspace(tmp_path / "open"))) as server:
        status, headers, body = _get(server, "/jobs.js")
    assert status == 200
    assert headers["Content-Type"] == "application/javascript; charset=utf-8"
    text = body.decode("utf-8")
    assert "/api/jobs/start" in text
    assert "/cancel" in text
    assert "Intent — not measured" in text
    assert "innerHTML" not in text


def test_the_companion_hooks_are_present_and_innerhtml_free(tmp_path):
    """The edited scripts carry the Phase 27 hooks and never use innerHTML."""
    with _serving(load_workspace(_write_workspace(tmp_path / "open"))) as server:
        status, _, body = _get(server, "/")
        assert status == 200
        fetched = {}
        for ref in _script_refs(body.decode("utf-8")):
            code, _, raw = _get(server, ref)
            assert code == 200, ref
            fetched[ref] = raw.decode("utf-8")
    assert "/jobs.js" in fetched
    assert "AturbJobs" in fetched["/prompt.js"]
    assert "AturbJobs" in fetched["/viewer.js"]
    assert "/api/report/" in fetched["/history.js"]
    assert "compare-drawing-img" in fetched["/spec.js"]
    assert "compare-render-img" in fetched["/viewer.js"]
    assert "Intent — not measured" in fetched["/viewer.js"]
    for ref, text in fetched.items():
        assert "innerHTML" not in text, ref


def test_the_static_files_on_disk_match_the_served_page(tmp_path):
    """The bundled static directory is what the live server serves."""
    with _serving(load_workspace(_write_workspace(tmp_path / "open"))) as server:
        status, _, body = _get(server, "/jobs.js")
    assert status == 200
    assert body == (STATIC / "jobs.js").read_bytes()


def test_the_empty_workspace_manifest_is_served(tmp_path):
    """The empty workspace answers 200 with empty=True for the browser path."""
    empty = tmp_path / "empty"
    empty.mkdir()
    with _serving(load_workspace(empty, allow_empty=True)) as server:
        status, _, body = _get(server, "/api/manifest")
    assert status == 200
    assert json.loads(body)["empty"] is True
