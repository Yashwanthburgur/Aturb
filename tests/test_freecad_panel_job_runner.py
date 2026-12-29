"""Offline tests for the panel job runner (no Qt, no FreeCAD)."""

from __future__ import annotations

import ast
import contextlib
import sys
import threading
import time
from pathlib import Path

import pytest

from aturb.agent.cancel import check_cancelled
from clients.freecad_panel.api_client import AturbApiError, AturbClient
from clients.freecad_panel.job_runner import (
    DEFAULT_JOB_TIMEOUT_S,
    DEFAULT_POLL_INTERVAL_S,
    JobCancelledNotice,
    cancel_panel_job,
    format_drift_warnings,
    format_grounded_construct_card,
    prepare_prompt_with_selection,
    run_panel_job,
)
from clients.freecad_panel.job_view_models import INTENT_UNMEASURED_LABEL
from clients.freecad_panel.selection_context import SelectedFeature
from clients.viewer.server import create_server, serve_in_thread
from clients.viewer.workspace import load_workspace

REPO_ROOT = Path(__file__).resolve().parents[1]
PANEL_DIR = REPO_ROOT / "clients" / "freecad_panel"
ALLOWED_TOP = sys.stdlib_module_names | {
    "FreeCAD", "FreeCADGui", "PySide", "PySide2", "PySide6", "clients",
}


def _write_workspace(root: Path) -> Path:
    """Write a minimal workspace with a manifest and return its folder."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n',
        encoding="utf-8")
    return root


@contextlib.contextmanager
def _serving(tmp_path: Path, **handlers):
    """Serve a minimal workspace over loopback and stop the server after."""
    server = create_server(load_workspace(_write_workspace(tmp_path / "open")),
                           port=0, **handlers)
    thread = serve_in_thread(server)
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_job_runner_constants_and_notice():
    """The runner exposes its defaults and a clean cancellation notice."""
    assert DEFAULT_POLL_INTERVAL_S == 0.25
    assert DEFAULT_JOB_TIMEOUT_S == 900.0
    assert issubclass(JobCancelledNotice, Exception)


def test_cancel_panel_job_none_inputs():
    """A missing client or job id cancels nothing."""
    assert cancel_panel_job(None, "job_1") is None
    assert cancel_panel_job(object(), None) is None
    assert cancel_panel_job(object(), "") is None


def test_run_panel_job_succeeds_and_streams_progress(tmp_path):
    """A generate job streams progress and returns the terminal snapshot."""
    fresh = load_workspace(_write_workspace(tmp_path / "fresh"))
    started_calls = []
    progress_statuses = []

    def generate_handler(requirement: str):
        assert requirement == "plate"
        time.sleep(0.2)
        return fresh, {"workspace": "fresh", "status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        client = AturbClient(server.bound_port)

        def on_started(job_id, started):
            started_calls.append((job_id, started["job_id"]))

        def on_progress(model):
            progress_statuses.append(model.status)

        snapshot = run_panel_job(
            client, "generate", {"requirement": "plate"},
            on_started=on_started, on_progress=on_progress,
            poll_interval_s=0.05)
        assert snapshot["status"] == "succeeded"
        assert snapshot["result"] == {"workspace": "fresh", "status": "ok"}
        assert started_calls and started_calls[0][0] == started_calls[0][1]
        assert progress_statuses[-1] == "succeeded"
        assert "queued" in progress_statuses or "running" in progress_statuses


def test_run_panel_job_returns_cancelled_snapshot(tmp_path):
    """A cooperative cancel surfaces as a cancelled snapshot with the reason."""
    entered = threading.Event()
    fresh = load_workspace(_write_workspace(tmp_path / "fresh"))

    def generate_handler(requirement: str):
        entered.set()
        for _ in range(2000):
            check_cancelled()
            time.sleep(0.01)
        return fresh, {"status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        client = AturbClient(server.bound_port)

        def on_started(job_id, started):
            def cancel_later():
                time.sleep(0.2)
                cancel_panel_job(client, job_id, "stop panel test")

            threading.Thread(target=cancel_later, daemon=True).start()

        snapshot = run_panel_job(
            client, "generate", {"requirement": "plate"},
            on_started=on_started, poll_interval_s=0.05)
        assert snapshot["status"] == "cancelled"
        assert "stop panel test" in snapshot["error"]


def test_run_panel_job_times_out(tmp_path):
    """A job that never reaches a terminal state raises a timeout error."""
    gate = threading.Event()
    entered = threading.Event()

    def generate_handler(requirement: str):
        entered.set()
        gate.wait(5.0)
        return None, {"status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        client = AturbClient(server.bound_port)
        with pytest.raises(AturbApiError) as exc:
            run_panel_job(client, "generate", {"requirement": "plate"},
                          poll_interval_s=0.05, timeout_s=0.3)
        assert "timed out" in exc.value.message
        gate.set()


def test_prepare_prompt_with_selection():
    """Edit/construct attach measured descriptors; generate never does."""
    features = (SelectedFeature(
        kind="planar_face",
        summary="planar face, normal=(0.0, 0.0, 1.0)",
        metrics={"normal": (0.0, 0.0, 1.0)}),)
    text, count = prepare_prompt_with_selection("edit", "make it deeper",
                                                features)
    assert count == 1
    assert text.startswith("make it deeper")
    assert "planar face" in text
    assert "FaceN" not in text and "EdgeN" not in text
    text, count = prepare_prompt_with_selection("construct", "build it",
                                                features)
    assert count == 1 and "planar face" in text
    text, count = prepare_prompt_with_selection("generate", "  build a plate  ",
                                                features)
    assert (text, count) == ("build a plate", 0)
    text, count = prepare_prompt_with_selection("edit", "make it deeper", ())
    assert (text, count) == ("make it deeper", 0)


def test_format_grounded_construct_card_labels():
    """Unmeasured steps show intent; measured steps show real pass/fail."""
    payload = {"status": "ok", "steps_completed": 2, "total_steps": 2,
               "steps": [
                   {"step_id": "s1", "title": "Add holes", "status": "ok",
                    "verify_focus": "holes aligned"},
                   {"step_id": "s2", "title": "Add fillet", "status": "ok",
                    "measured_checks": [{"name": "volume", "status": "pass"}]},
               ]}
    card = format_grounded_construct_card(payload)
    assert card.title == "Construct complete"
    unmeasured = next(line for line in card.lines if line.startswith("s1"))
    assert INTENT_UNMEASURED_LABEL in unmeasured
    assert "passed" not in unmeasured.lower()
    assert "verified" not in unmeasured.lower()
    measured = next(line for line in card.lines if line.startswith("s2"))
    assert "Measured — passed" in measured


def test_format_grounded_construct_card_failed_step():
    """A measured step that failed shows Measured — failed and the error."""
    payload = {"status": "error", "failed_step": "s2", "steps_completed": 1,
               "total_steps": 2,
               "steps": [
                   {"step_id": "s1", "title": "Add holes", "status": "ok",
                    "measured_checks": [{"name": "volume", "status": "pass"}]},
                   {"step_id": "s2", "title": "Add fillet", "status": "error",
                    "measured_checks": [{"name": "volume", "status": "fail"}]},
               ]}
    card = format_grounded_construct_card(payload)
    assert card.is_error is True
    failed = next(line for line in card.lines if line.startswith("s2"))
    assert "Measured — failed" in failed
    assert any(line.startswith("Failed at:") for line in card.lines)


def test_format_drift_warnings():
    """Drift advisories format as compact [category] warnings."""
    warnings = format_drift_warnings({"drift_advisories": [
        {"parameter": "hole_diameter", "category": "coupled",
         "message": "not mentioned"},
        {"kind": "unexpected", "message": "unmentioned"},
        "plain advisory",
    ]})
    assert warnings == (
        "[coupled] hole_diameter: not mentioned",
        "[unexpected] unmentioned",
        "[advisory] plain advisory",
    )
    assert format_drift_warnings(None) == ()
    assert format_drift_warnings({}) == ()


def test_panel_files_pass_the_thin_client_boundary():
    """Every panel module imports only stdlib, Qt or clients.freecad_panel."""
    for py_file in sorted(PANEL_DIR.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    modules = [f".{node.module or ''}"]
                else:
                    modules = [node.module or ""]
            else:
                continue
            for module in modules:
                top = module.split(".")[0]
                assert top != "aturb", f"{py_file}: forbidden import {module}"
                if top == "clients":
                    assert module == "clients.freecad_panel" or module.startswith(
                        "clients.freecad_panel."
                    ), f"{py_file}: forbidden import {module}"
                else:
                    assert top in ALLOWED_TOP, (
                        f"{py_file}: forbidden import {module}")
