"""Offline tests for the viewer drawing-spec API and construct integration."""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import subprocess
import sys
import threading
from pathlib import Path

from PIL import Image

from aturb.agent.config import agent_settings
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.spec import DrawingSpec, SpecNotes, SpecUnknown, save_spec
from aturb.agent.types import ModelResponse
from aturb.packs import load_manifest
from clients.viewer.construct_api import ConstructService
from clients.viewer.server import ViewerServer
from clients.viewer.spec_api import SpecService
from clients.viewer.workspace import load_workspace
from packs.stub.runner import StubRunner

ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(ROOT / "packs" / "stub" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
PLAN = json.dumps({"summary": "base then details", "steps": [
    {"title": "base", "instruction": "build base", "verify_focus": "solid"},
    {"title": "details", "instruction": "add details", "verify_focus": "holes"}]})
REPLY = """SUMMARY: Rectangular plate
NOTES:
material: unknown
thickness_mm: unknown
units: mm
projection_angle: unknown
scale: unknown
hole_count: unknown
hole_diameters_mm: none
UNKNOWN: projection_angle | Which projection angle is shown?
"""


class _Vision:
    def complete(self, request):
        return ModelResponse(REPLY, 100, 50)


class _Coder:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(self.answers[index], 100, 50)


def _workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n'
        'is_single_solid = true\nbbox_size = [70.0, 40.0, 2.0]\nhole_count = 0\nholes = []\n',
        encoding="utf-8")
    return root


def _spec_service(lock=None, *, vision=True) -> SpecService:
    return SpecService(lock=lock, config_loader=lambda: {"agent": {"model": "fake"}},
                       client_factory=(lambda settings: _Vision()) if vision else None)


@contextlib.contextmanager
def _serving(workspace: Path, *, spec_service=None, construct_handler=None):
    server = ViewerServer(load_workspace(workspace), 0, spec_service=spec_service,
                          construct_handler=construct_handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _post(server, path: str, payload: dict) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8")
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=30)
    try:
        connection.putrequest("POST", path, skip_host=True)
        connection.putheader("Host", f"127.0.0.1:{server.bound_port}")
        connection.putheader("Origin", f"http://127.0.0.1:{server.bound_port}")
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _get(server, path: str):
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=20)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.getheader("Content-Type"), response.read()
    finally:
        connection.close()


def _png(path: Path) -> bytes:
    Image.new("RGB", (32, 32), (220, 220, 220)).save(path, format="PNG")
    return path.read_bytes()


def _upload(data: bytes, *, filename="sheet.png", media="image/png") -> dict:
    return {"filename": filename, "media_type": media,
            "data_b64": base64.b64encode(data).decode("ascii")}


def _write_spec(root: Path, status: str) -> None:
    unknowns = () if status == "confirmed" else (
        SpecUnknown("u_projection", "projection_angle", "Which projection?"),)
    projection = "third" if status == "confirmed" else "unknown"
    save_spec(DrawingSpec(status, "sheet.png", "Plate", SpecNotes(
        projection_angle=projection), (), unknowns=unknowns), root)


def _construct_workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    result = generate_part("Build a plate", root, _Coder([GOOD]),
                           StubRunner(
                               settings={}, pack_dir=STUB_PACK.pack_dir),
                           agent_settings(
                               {"agent": {"model": "fake"}}), STUB_PACK,
                           timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    _write_spec(root, "confirmed")
    (root / "drawings").mkdir(exist_ok=True)
    (root / "drawings" / "sheet.png").write_bytes(b"drawing")
    return root


def _construct_service(client) -> ConstructService:
    config = {"active_pack": "stub", "timeouts": {"build_s": 60},
              "agent": {"model": "fake", "api_key_env": "ATURB_AGENT_API_KEY", "max_attempts": 1}}
    return ConstructService(config_loader=lambda: config, packs_root=ROOT / "packs",
                            client_factory=lambda settings, key: client)


def test_get_spec_empty_is_read_only_and_spec_js(tmp_path):
    root = _workspace(tmp_path / "ws")
    before = {path.relative_to(root): path.read_bytes()
              for path in root.rglob("*") if path.is_file()}
    with _serving(root) as server:
        status, _, body = _get(server, "/api/spec")
        assert status == 200 and json.loads(body) == {"present": False}
        status, content_type, body = _get(server, "/spec.js")
        assert status == 200 and "application/javascript" in content_type
        assert b"Drawing-spec" in body
    after = {path.relative_to(root): path.read_bytes()
             for path in root.rglob("*") if path.is_file()}
    assert after == before


def test_read_validation_and_missing_vision(tmp_path):
    root = _workspace(tmp_path / "ws")
    data = _png(tmp_path / "sheet.png")
    with _serving(root, spec_service=_spec_service(vision=False)) as server:
        assert _post(server, "/api/spec/read",
                     _upload(data, media="text/plain"))[0] == 400
        assert _post(server, "/api/spec/read",
                     _upload(data, filename="../sheet.png"))[0] == 400
        assert _post(server, "/api/spec/read", _upload(data))[0] == 400
        huge = b"0" * (10 * 1024 * 1024 + 1)
        assert _post(server, "/api/spec/read", _upload(huge))[0] == 400


def test_read_lock_large_upload_and_confirm(tmp_path):
    root = _workspace(tmp_path / "ws")
    data = _png(tmp_path / "sheet.png") + b"\0" * 100_000
    lock = threading.Lock()
    service = _spec_service(lock)
    def dummy(workspace, options): return (None, {})
    with _serving(root, spec_service=service, construct_handler=dummy) as server:
        lock.acquire()
        assert _post(server, "/api/spec/read", _upload(data))[0] == 409
        lock.release()
        status, payload = _post(server, "/api/spec/read", _upload(data))
        assert status == 200 and payload["status"] == "ok"
        assert payload["spec"]["status"] == "pending"
        assert (root / "spec.toml").is_file() and (root / "spec.md").is_file()
        assert _post(server, "/api/spec/confirm", {})[0] == 400
        status, payload = _post(
            server, "/api/spec/confirm", {"overrides": {"projection_angle": "third"}})
        assert status == 200 and payload["spec"]["status"] == "confirmed"
        status, payload = _post(server, "/api/construct", _upload(data))
        assert status == 413


def test_construct_from_confirmed_spec_preserves_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_AGENT_API_KEY", "test-only-key")
    root = _construct_workspace(tmp_path)
    client = _Coder([PLAN, GOOD, GOOD])
    with _serving(root, construct_handler=_construct_service(client)) as server:
        assert _post(server, "/api/construct",
                     {"use_confirmed_spec": "true"})[0] == 400
        assert _post(server, "/api/construct",
                     {"prompt": "x", "use_confirmed_spec": True})[0] == 400
        _write_spec(root, "pending")
        assert _post(server, "/api/construct",
                     {"use_confirmed_spec": True})[0] == 400
        _write_spec(root, "confirmed")
        status, payload = _post(server, "/api/construct",
                                {"use_confirmed_spec": True})
    assert status == 200 and payload["status"] == "ok"
    assert payload["spec_checks"] and all(
        check["passed"] for check in payload["spec_checks"])
    assert (root / "spec.toml").is_file() and (root / "spec.md").is_file()
    assert (root / "drawings" / "sheet.png").read_bytes() == b"drawing"


def test_spec_imports_stay_lazy():
    code = ("import sys; import clients.viewer.spec_api, clients.viewer.construct_api; "
            "print('build123d' in sys.modules, 'PIL' in sys.modules)")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip().splitlines()[-1] == "False False"
