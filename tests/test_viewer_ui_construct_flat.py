"""Offline contract tests for the browser viewer and FreeCAD panel UI."""

from __future__ import annotations

import contextlib
import json
import threading
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.types import ModelResponse
from aturb.packs import load_manifest
from clients.freecad_panel.api_client import AturbApiError, AturbClient
from clients.freecad_panel.view_models import (
    construct_result_card,
    flat_pattern_summary,
)
from clients.viewer.construct_api import ConstructService
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
PLAN_JSON = json.dumps({
    "summary": "base then holes",
    "steps": [
        {"title": "base", "instruction": "build the base", "verify_focus": "solid"},
        {"title": "holes", "instruction": "add holes", "verify_focus": "holes"},
    ],
})


class _FakeClient:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


def _config():
    return {"active_pack": "stub", "timeouts": {"build_s": 60},
            "agent": {"model": "fake-model", "api_key_env": "ATURB_AGENT_API_KEY",
                      "max_attempts": 1}}


def _service(client):
    return ConstructService(
        config_loader=_config, packs_root=REPO_ROOT / "packs",
        client_factory=lambda settings, api_key: client, lock=None)


def _workspace(tmp_path):
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient([GOOD]),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        agent_settings({"agent": {"model": "fake-model"}}), STUB_PACK,
        timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    return workspace


@contextlib.contextmanager
def _serving(workspace, construct_handler=None):
    instance = ViewerServer(load_workspace(workspace), 0,
                            construct_handler=construct_handler)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)


def _write_flat_workspace(root, status: str | None = "ok"):
    root.mkdir(parents=True, exist_ok=True)
    lines = ['status = "ok"', 'part_id = "part0001"', 'stop_reason = "built"']
    if status is not None:
        lines.append("[flat_pattern]")
        lines.append(f'status = "{status}"')
        if status == "ok":
            lines.append('flat_length_mm = 130.796')
            lines.append('flat_width_mm = 40.0')
            lines.append('thickness_mm = 2.0')
            lines.append('bend_count = 2')
            lines.append('k_factor = 0.4')
            lines.append('method = "SheetMetal V1"')
            lines.append('dxf = "project/out/part0001/flat.dxf"')
        else:
            lines.append('error = "unfold failed"')
    (root / "result.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    dxf_dir = root / "project" / "out" / "part0001"
    dxf_dir.mkdir(parents=True, exist_ok=True)
    (dxf_dir / "flat.dxf").write_bytes(b"0\nSECTION\n0\nEOF\n")
    return root


def test_index_html_wires_construct_and_flat_pattern():
    html = (REPO_ROOT / "clients" / "viewer" / "static" /
            "index.html").read_text(encoding="utf-8")
    assert "construct-submit" in html
    assert "flat-pattern-panel" in html
    assert "flat-pattern-download" in html
    assert "/api/flat-pattern/dxf" in html


def test_viewer_js_wires_construct_and_flat_pattern():
    js = (REPO_ROOT / "clients" / "viewer" / "static" /
          "viewer.js").read_text(encoding="utf-8")
    assert "/api/construct" in js
    assert "/api/flat-pattern/dxf" in js
    assert 'status === "ok"' in js
    assert 'status === "error"' in js
    assert "innerHTML" not in js
    assert "http://" not in js
    assert "https://" not in js


def test_construct_part_hits_construct_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_AGENT_API_KEY", "TEST_SECRET")
    workspace = _workspace(tmp_path)
    client = _FakeClient([PLAN_JSON, GOOD, GOOD])
    service = _service(client)
    with _serving(workspace, construct_handler=service) as server:
        port = server.server_address[1]
        api = AturbClient(port)
        result = api.construct_part("Build a plate")
        assert result["status"] == "ok"
        assert result["steps_completed"] == 2
        assert result["total_steps"] == 2


def test_fetch_flat_pattern_dxf_returns_bytes_and_filename(tmp_path):
    root = _write_flat_workspace(tmp_path / "workspace", "ok")
    with _serving(root) as server:
        port = server.server_address[1]
        api = AturbClient(port)
        data, filename = api.fetch_flat_pattern_dxf()
        assert data == b"0\nSECTION\n0\nEOF\n"
        assert filename == "part0001_flat.dxf"


def test_fetch_flat_pattern_dxf_raises_on_prismatic(tmp_path):
    root = _write_flat_workspace(tmp_path / "workspace", None)
    with _serving(root) as server:
        port = server.server_address[1]
        api = AturbClient(port)
        with pytest.raises(AturbApiError) as exc:
            api.fetch_flat_pattern_dxf()
        assert exc.value.status == 404


def test_flat_pattern_summary_none_for_prismatic():
    assert flat_pattern_summary({}) is None
    assert flat_pattern_summary({"status": "ok"}) is None


def test_flat_pattern_summary_ok():
    manifest = {"flat_pattern": {
        "status": "ok", "flat_length_mm": 130.796, "flat_width_mm": 40.0,
        "thickness_mm": 2.0, "bend_count": 2, "k_factor": 0.4,
        "method": "SheetMetal V1", "dxf": "project/out/part0001/flat.dxf",
    }}
    summary = flat_pattern_summary(manifest)
    assert summary is not None
    assert summary.can_download_dxf is True
    assert any("130.796" in line for line in summary.lines)
    assert any("40.000" in line for line in summary.lines)
    assert any("2" in line for line in summary.lines)


def test_flat_pattern_summary_error():
    manifest = {"flat_pattern": {"status": "error", "error": "unfold failed"}}
    summary = flat_pattern_summary(manifest)
    assert summary is not None
    assert summary.can_download_dxf is False
    assert any("unfold failed" in line for line in summary.lines)


def test_construct_result_card_full_pass():
    payload = {
        "status": "ok", "steps_completed": 3, "total_steps": 3,
        "active_revision": "r0003", "failed_step": "", "error": "",
        "steps": [
            {"step_id": "step_01", "title": "base", "status": "ok"},
            {"step_id": "step_02", "title": "holes", "status": "ok"},
            {"step_id": "step_03", "title": "pocket", "status": "ok"},
        ],
    }
    card = construct_result_card(payload)
    assert card.is_error is False
    assert "3/3" in card.lines[0]
    assert any("r0003" in line for line in card.lines)


def test_construct_result_card_partial_failure():
    payload = {
        "status": "error", "steps_completed": 1, "total_steps": 3,
        "active_revision": "r0001", "failed_step": "step_02", "error": "build failed",
        "steps": [
            {"step_id": "step_01", "title": "base", "status": "ok"},
            {"step_id": "step_02", "title": "holes", "status": "error"},
        ],
    }
    card = construct_result_card(payload)
    assert card.is_error is True
    assert "1/3" in card.lines[0]
    assert any("step_02" in line for line in card.lines)
    assert any("build failed" in line for line in card.lines)
