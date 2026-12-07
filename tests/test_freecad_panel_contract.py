"""Contract tests: the panel client against the real viewer server."""

from __future__ import annotations

import contextlib
import threading
import zipfile
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.seed import seed_workspace
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.config import active_pack, load_config, timeout_s
from aturb.packs import default_packs_root, discover, load_manifest, load_runner
from clients.freecad_panel.api_client import AturbApiError, AturbClient
from clients.freecad_panel.doc_sync import has_active_part
from clients.viewer.edit_api import EditService
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
INSTRUCTION = "Make the plate 10 mm thick"


class _FakeClient:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


def _settings():
    return agent_settings({"agent": {"model": "fake-model"}})


def _workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient([GOOD]),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    assert result.status == "ok", result.error
    return workspace


def _service(client):
    config = {"active_pack": "stub", "timeouts": {"build_s": 60},
              "agent": {"model": "fake-model", "api_key_env": "ATURB_AGENT_API_KEY",
                        "max_attempts": 3}}
    return EditService(
        config_loader=lambda: config, packs_root=REPO_ROOT / "packs",
        client_factory=lambda settings, api_key: client, lock=None)


@contextlib.contextmanager
def _serving(workspace, service):
    instance = ViewerServer(load_workspace(workspace), 0,
                            edit_handler=service.edit, rollback_handler=service.rollback)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)


def test_panel_client_against_real_server(tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_AGENT_API_KEY", "TEST_CONTRACT_SECRET")
    workspace = _workspace(tmp_path)
    client = _FakeClient(["ASK: How much bigger?", GOOD, GOOD])
    service = _service(client)
    with _serving(workspace, service) as server:
        port = server.server_address[1]
        api = AturbClient(port)
        manifest = api.get_manifest()
        assert manifest["status"] == "ok"
        assert manifest["part_id"] == "part0001"
        result = api.edit("make it bigger")
        assert result["status"] == "question"
        assert result["question"] == "How much bigger?"
        history = api.get_history()
        assert history["active_revision"] == "r0001"
        assert history["pending_revision"] is None
        result = api.edit("first change")
        assert result["status"] == "pending"
        assert result["change_report"] is not None
        rev_id = result["revision_id"]
        api.reject(rev_id)
        history = api.get_history()
        assert history["active_revision"] == "r0001"
        result = api.edit("second change")
        assert result["status"] == "pending"
        rev_id = result["revision_id"]
        cand_native = tmp_path / "cand.FCStd"
        api.download_pending("native_file", cand_native)
        assert cand_native.is_file() and cand_native.stat().st_size > 0
        cand_step = tmp_path / "cand.step"
        api.download_pending("step_file", cand_step)
        assert cand_step.is_file() and cand_step.stat().st_size > 0
        api.approve(rev_id)
        with pytest.raises(AturbApiError) as exc:
            api.download_pending("native_file", tmp_path / "cand2.FCStd")
        assert exc.value.status == 404
        history = api.get_history()
        assert history["active_revision"] == rev_id
        step_path = tmp_path / "out.step"
        api.download("step_file", step_path)
        assert step_path.is_file() and step_path.stat().st_size > 0
        native_path = tmp_path / "out.native"
        api.download("native_file", native_path)
        assert native_path.is_file() and native_path.stat().st_size > 0
        api.rollback("r0001")
        history = api.get_history()
        assert history["active_revision"] == "r0001"


def test_panel_client_downloads_the_renders_of_the_real_server(
        tmp_path, monkeypatch):
    """The panel client downloads the active and the pending sheet render."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", "TEST_CONTRACT_SECRET")
    workspace = _workspace(tmp_path)
    service = _service(_FakeClient([GOOD, GOOD]))
    with _serving(workspace, service) as server:
        port = server.server_address[1]
        api = AturbClient(port)
        manifest = api.get_manifest()
        assert "sheet" in manifest["renders"]
        dest = tmp_path / "sheet.png"
        api.download_render("sheet", dest)
        assert dest.is_file() and dest.stat().st_size > 0
        result = api.edit("make it bigger")
        assert result["status"] == "pending"
        assert "sheet" in result["pending_renders"]
        pending_dest = tmp_path / "pending_sheet.png"
        api.download_render("sheet", pending_dest, pending=True)
        assert pending_dest.is_file() and pending_dest.stat().st_size > 0
        with pytest.raises(AturbApiError) as exc:
            api.download_render("nope", tmp_path / "nope.png")
        assert exc.value.status == 404


@pytest.mark.freecad
def test_panel_client_against_real_freecad_workspace(tmp_path):
    if not LOCAL_CONFIG.is_file():
        pytest.skip("the local FreeCAD configuration is not on this machine")
    cfg = load_config(LOCAL_CONFIG)
    root = default_packs_root()
    manifests = discover(root)
    name = active_pack(cfg)
    runner = load_runner(name, cfg, root)
    pack = manifests[name]
    seconds = timeout_s(cfg)
    part_file = (REPO_ROOT / "evals" / "tasks" / "plate_2holes" / "project"
                 / "parts" / "plt0001_base_plate.py")
    workspace = tmp_path / "workspace"
    result = seed_workspace(part_file, workspace,
                            "plt0001", runner, pack, seconds)
    assert result.status == "ok", result.error
    service = _service(_FakeClient([GOOD]))
    with _serving(workspace, service) as server:
        port = server.server_address[1]
        api = AturbClient(port)
        manifest = api.get_manifest()
        assert has_active_part(manifest) is True
        dest = tmp_path / "plate.FCStd"
        api.download("native_file", dest)
        assert dest.is_file() and dest.stat().st_size > 0
        assert zipfile.is_zipfile(dest)
