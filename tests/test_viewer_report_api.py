"""Offline tests for the self-contained HTML receipt report endpoint (P27-01).

Every test runs against a real loopback server with hand-written workspaces.
No test leaves the machine, needs FreeCAD or calls a provider.
"""

from __future__ import annotations

import base64
import contextlib
import http.client
from pathlib import Path

from aturb.agent.revisions import (
    RevisionEntry,
    WorkspaceHistory,
    write_history,
)
from clients.viewer.report_api import INTENT_UNMEASURED_LABEL
from clients.viewer.server import create_server, serve_in_thread
from clients.viewer.workspace import load_workspace

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

CHANGE_REPORT = (
    "param_changes = [['flange_diameter', '40', '50']]\n"
    "fact_changes = [['volume', '1000.000', '1600.000']]\n"
    "warnings = ['check the bolt circle']\n"
    "drift_advisories = [{param = 'hole_depth', before = '10', after = '12',"
    " kind = 'drift', driver = '', message = 'hole_depth changed"
    " (10 -> 12) but the instruction did not mention it'}]\n")


def _write(folder: Path, name: str, text: str) -> Path:
    """Write one text file into folder, creating the folder when needed."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder


def _plain_workspace(root: Path) -> Path:
    """Write a plain workspace whose manifest declares one sheet render."""
    (root / "renders").mkdir(parents=True, exist_ok=True)
    (root / "renders" / "sheet.png").write_bytes(PNG_BYTES)
    return _write(root, "result.toml",
                  'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n'
                  'instruction = "A plate 120 mm by 60 mm"\n'
                  '[renders]\nsheet = "renders/sheet.png"\n')


def _versioned_workspace(root: Path) -> Path:
    """Write a history whose r0001 is active and r0002 holds a change report."""
    _write(root / "revisions" / "r0001", "result.toml",
           'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n')
    _write(root / "revisions" / "r0002", "result.toml",
           'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n')
    _write(root / "revisions" / "r0002", "change_report.toml", CHANGE_REPORT)
    entries = (
        RevisionEntry(id="r0001", parent="", kind="initial", status="ok",
                      stop_reason="built", instruction="", attempts=1,
                      prompt_version="v1", rel_dir="revisions/r0001"),
        RevisionEntry(id="r0002", parent="r0001", kind="edit", status="ok",
                      stop_reason="built", instruction="make it bigger",
                      attempts=1, prompt_version="v1", rel_dir="revisions/r0002"),
    )
    write_history(root, WorkspaceHistory(active_revision="r0001",
                                         revisions=entries))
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
    """Answer one GET; the path is sent exactly as it is written."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=30)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def test_active_report_is_self_contained_html(tmp_path):
    """The active report answers inline HTML with the render embedded."""
    with _serving(load_workspace(_plain_workspace(tmp_path / "open"))) as server:
        status, headers, body = _get(server, "/api/report/active.html")
    text = body.decode("utf-8")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert headers["Content-Disposition"].startswith("inline;")
    assert "part0001" in text
    assert "data:image/png;base64," in text
    assert "http://" not in text and "https://" not in text
    assert "<script" not in text and "<link" not in text


def test_download_parameter_serves_an_attachment(tmp_path):
    """download=1 answers with an attachment disposition and a file name."""
    with _serving(load_workspace(_plain_workspace(tmp_path / "open"))) as server:
        status, headers, _ = _get(server, "/api/report/active.html?download=1")
    assert status == 200
    assert headers["Content-Disposition"].startswith("attachment;")
    assert 'filename="aturb_report_active.html"' in headers["Content-Disposition"]


def test_report_of_the_active_revision_of_a_history(tmp_path):
    """r0001 is the active revision and its report shows its manifest data."""
    with _serving(load_workspace(
            _versioned_workspace(tmp_path / "open"))) as server:
        status, _, body = _get(server, "/api/report/r0001.html")
    text = body.decode("utf-8")
    assert status == 200
    assert "part0001" in text and "r0001" in text


def test_report_of_an_older_revision_shows_its_change_report(tmp_path):
    """r0002's report shows its parameter diff, fact delta and drift advisory."""
    with _serving(load_workspace(
            _versioned_workspace(tmp_path / "open"))) as server:
        status, _, body = _get(server, "/api/report/r0002.html")
    text = body.decode("utf-8")
    assert status == 200
    assert "flange_diameter" in text
    assert "1600.000" in text
    assert "hole_depth changed" in text
    assert "check the bolt circle" in text


def test_manifest_text_is_escaped_in_the_report(tmp_path):
    """A hostile part_id and instruction are escaped, never executed."""
    root = _write(tmp_path / "open", "result.toml",
                  'status = "ok"\npart_id = "<script>alert(1)</script>"\n'
                  'stop_reason = "built"\n'
                  'instruction = "<img src=x onerror=alert(2)>"\n')
    with _serving(load_workspace(root)) as server:
        status, _, body = _get(server, "/api/report/active.html")
    text = body.decode("utf-8")
    assert status == 200
    assert "<script>" not in text
    assert "<img" not in text


def test_unmeasured_steps_are_never_shown_as_measured(tmp_path):
    """Steps with only a verify_focus show the intent label, never a verdict."""
    root = _write(tmp_path / "open", "result.toml",
                  'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n'
                  '[[steps]]\ntitle = "add flange"\nverify_focus = "valid solid"\n'
                  '[[steps]]\ntitle = "add holes"\nverify_focus = "hole count"\n')
    with _serving(load_workspace(root)) as server:
        status, _, body = _get(server, "/api/report/active.html")
    text = body.decode("utf-8")
    assert status == 200
    assert INTENT_UNMEASURED_LABEL in text
    assert "Measured — passed" not in text
    assert "Measured — failed" not in text
    assert "Verified" not in text


def test_measured_steps_may_show_the_measured_label(tmp_path):
    """A step with real measured checks is allowed to show a measured label."""
    root = _write(tmp_path / "open", "result.toml",
                  'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n'
                  '[[steps]]\ntitle = "base solid"\n'
                  'measured_checks = [{key = "volume", op = "gte",'
                  ' expected = 1.0, measured_after = 2.0, passed = true}]\n')
    with _serving(load_workspace(root)) as server:
        status, _, body = _get(server, "/api/report/active.html")
    text = body.decode("utf-8")
    assert status == 200
    assert "Measured — passed" in text


def test_bad_report_targets_answer_404(tmp_path):
    """Traversal, paths, wrong extensions and unknown revisions are refused."""
    with _serving(load_workspace(_plain_workspace(tmp_path / "open"))) as server:
        for path in ("/api/report/../secret.html",
                     "/api/report/r0001/extra.html",
                     "/api/report/active.txt",
                     "/api/report/.html",
                     "/api/report/r9999.html"):
            status, _, _ = _get(server, path)
            assert status == 404, path


def test_report_on_an_empty_workspace_answers_404(tmp_path):
    """An empty workspace has no revision to report on."""
    empty = tmp_path / "empty"
    empty.mkdir()
    with _serving(load_workspace(empty, allow_empty=True)) as server:
        status, _, _ = _get(server, "/api/report/active.html")
    assert status == 404
