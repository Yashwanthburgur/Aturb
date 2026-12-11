"""End-to-end flat-pattern metadata, revision, viewer, and native-pack tests."""

from __future__ import annotations

import contextlib
import http.client
import json
from dataclasses import replace
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.construct import _sync_workspace
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import (
    active_revision_dir,
    ensure_history,
    read_manifest,
    rollback_revision,
)
from aturb.agent.types import ModelResponse
from aturb.config import active_pack, load_config
from aturb.packs import default_packs_root, load_manifest, load_runner
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
FREECAD_PACK = load_manifest(REPO_ROOT / "packs" / "freecad" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
DXF = b"0\nSECTION\n0\nEOF\n"

U_CHANNEL = '''import sheetmetal as sm

def build(doc):
    base = sm.make_base_plate(doc, 80.0, 40.0, 2.0)
    edge1 = sm.find_edge_by_midpoint(base, (0.0, 20.0, 2.0))
    bend1 = sm.add_flange(doc, base, edge1, 25.0, name="Bend1")
    edge2 = sm.find_edge_by_midpoint(bend1, (80.0, 20.0, 2.0))
    return sm.add_flange(doc, bend1, edge2, 25.0, name="Bend2")
'''

PRISMATIC = '''import FreeCAD as App
import Part

def build(doc):
    body = doc.addObject("PartDesign::Body", "Body")
    sketch = body.newObject("Sketcher::SketchObject", "PlateSketch")
    points = [App.Vector(0, 0, 0), App.Vector(20, 0, 0),
              App.Vector(20, 10, 0), App.Vector(0, 10, 0)]
    for index in range(4):
        sketch.addGeometry(Part.LineSegment(points[index], points[(index + 1) % 4]), False)
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sketch
    pad.Length = 2.0
    return body
'''


class _FakeClient:
    def __init__(self, answer: str = GOOD):
        self.answer = answer

    def complete(self, request):
        return ModelResponse(text=self.answer, input_tokens=10, output_tokens=5)


def _settings() -> dict:
    return agent_settings({"agent": {"model": "fake", "max_attempts": 1,
                                     "render_views": False}})


class _FlatRunner:
    """Stub runner with a replaceable unfold outcome and real DXF artifact."""

    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.stub = StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)

    def info(self):
        return self.stub.info()

    def build(self, request):
        result = self.stub.build(request)
        if result.status != "ok":
            return result
        artifacts = dict(result.artifacts)
        try:
            if self.fail:
                raise RuntimeError("mock unfold failure")
            path = Path(request.project_root) / "out" / \
                request.part_id / "flat.dxf"
            path.write_bytes(DXF)
            relative = path.relative_to(Path(request.project_root)).as_posix()
            artifacts["dxf"] = relative
            flat = {"status": "ok", "flat_length_mm": 130.796,
                    "flat_width_mm": 40.0, "thickness_mm": 2.0,
                    "bend_count": 2, "k_factor": 0.4,
                    "method": "test-v1", "dxf": relative}
        except Exception as exc:
            flat = {"status": "error", "k_factor": 0.4, "error": str(exc)}
        diagnostics = dict(result.native_diagnostics)
        diagnostics["flat_pattern"] = flat
        return replace(result, artifacts=artifacts, native_diagnostics=diagnostics)


def _generate(tmp_path: Path, runner=None):
    workspace = tmp_path / "workspace"
    runner = runner or StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)
    result = generate_part("Build a plate", workspace, _FakeClient(), runner,
                           _settings(), STUB_PACK, timeout_s=60)
    write_generate_manifest(result)
    assert result.status == "ok", result.error
    return workspace, result


@contextlib.contextmanager
def _serving(workspace_dir: Path):
    server = ViewerServer(load_workspace(workspace_dir), 0)
    import threading
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(server: ViewerServer, path: str):
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=30)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def _view_workspace(root: Path, status: str | None = None,
                    dxf: str = "project/out/part0001/flat.dxf") -> Path:
    root.mkdir(parents=True)
    lines = ['status = "ok"', 'part_id = "part0001"']
    if status is not None:
        lines.extend(["[flat_pattern]", f'status = "{status}"'])
        if status == "ok":
            lines.append(f'dxf = "{dxf}"')
        else:
            lines.append('error = "unfold failed"')
    (root / "result.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    target = root / "project" / "out" / "part0001" / "flat.dxf"
    target.parent.mkdir(parents=True)
    target.write_bytes(DXF)
    return root


def test_manifest_round_trip_with_flat_pattern(tmp_path):
    workspace, result = _generate(tmp_path, _FlatRunner())
    flat = read_manifest(workspace / "result.toml")["flat_pattern"]
    assert result.build_status == "ok" and flat["status"] == "ok"
    assert flat["flat_length_mm"] == pytest.approx(130.796)
    assert flat["flat_width_mm"] == 40.0 and flat["thickness_mm"] == 2.0
    assert flat["bend_count"] == 2 and flat["k_factor"] == 0.4 and flat["method"] == "test-v1"
    assert (workspace / flat["dxf"]).read_bytes() == DXF


def test_unfold_error_is_nonfatal_and_prismatic_manifest_is_unchanged(tmp_path):
    workspace, result = _generate(tmp_path / "failed", _FlatRunner(fail=True))
    flat = read_manifest(workspace / "result.toml")["flat_pattern"]
    assert result.status == "ok" and result.build_status == "ok"
    assert result.step_path is not None and result.step_path.is_file()
    assert flat["status"] == "error" and flat["error"] == "mock unfold failure"
    assert "dxf" not in flat
    plain, _ = _generate(tmp_path / "plain")
    text = (plain / "result.toml").read_text(encoding="utf-8")
    assert "flat_pattern" not in read_manifest(plain / "result.toml")
    assert "[flat_pattern]" not in text


def test_revision_rollback_and_construct_sync_preserve_dxf(tmp_path):
    workspace, _ = _generate(tmp_path, _FlatRunner())
    ensure_history(workspace)
    edited = edit_part(workspace, "Change the plate", _FakeClient(), _FlatRunner(),
                       _settings(), STUB_PACK, timeout_s=60)
    assert edited.promoted is True
    revision = active_revision_dir(workspace)
    flat = read_manifest(revision / "result.toml")["flat_pattern"]
    assert (revision / flat["dxf"]).read_bytes() == DXF
    (workspace / flat["dxf"]).unlink()
    _sync_workspace(workspace)
    assert (workspace / flat["dxf"]).read_bytes() == DXF
    rollback_revision(workspace, "r0001")
    loaded = load_workspace(workspace)
    relative = loaded.manifest["flat_pattern"]["dxf"]
    assert (loaded.root / relative).read_bytes() == DXF


def test_viewer_serves_flat_pattern_dxf_and_manifest(tmp_path):
    root = _view_workspace(tmp_path / "workspace", "ok")
    with _serving(root) as server:
        status, headers, body = _get(server, "/api/flat-pattern/dxf")
        manifest_status, _, manifest_body = _get(server, "/api/manifest")
    assert status == 200 and body == DXF
    assert headers["Content-Type"] == "application/dxf"
    assert headers["Content-Disposition"] == 'attachment; filename="part0001_flat.dxf"'
    assert manifest_status == 200
    assert json.loads(manifest_body)["flat_pattern"]["status"] == "ok"


def test_viewer_prismatic_part_has_no_flat_pattern(tmp_path):
    root = _view_workspace(tmp_path / "workspace")
    with _serving(root) as server:
        status, _, _ = _get(server, "/api/flat-pattern/dxf")
        _, _, body = _get(server, "/api/manifest")
    assert status == 404 and "flat_pattern" not in json.loads(body)


def test_viewer_flat_pattern_error_is_not_served(tmp_path):
    root = _view_workspace(tmp_path / "workspace", "error")
    with _serving(root) as server:
        status, _, _ = _get(server, "/api/flat-pattern/dxf")
    assert status == 404


def test_viewer_flat_pattern_traversal_is_not_served(tmp_path):
    root = _view_workspace(tmp_path / "workspace", "ok", "../../secret.txt")
    with _serving(root) as server:
        status, _, body = _get(server, "/api/flat-pattern/dxf")
    assert status == 404 and body != DXF


def _real_generate(tmp_path: Path, source: str) -> Path:
    if not LOCAL_CONFIG.is_file():
        pytest.skip("the local FreeCAD configuration is not on this machine")
    cfg = load_config(LOCAL_CONFIG)
    cmd = cfg.get("packs", {}).get("freecad", {}).get("cmd", "")
    if active_pack(cfg) != "freecad" or not cmd or not Path(cmd).is_file():
        pytest.skip("the configured FreeCAD executable is not available")
    runner = load_runner("freecad", cfg, default_packs_root())
    workspace = tmp_path / "workspace"
    result = generate_part("Build a part", workspace, _FakeClient(source), runner,
                           _settings(), FREECAD_PACK, timeout_s=180)
    write_generate_manifest(result)
    missing = ("SheetMetalCmd", "SheetMetalUnfoldCmd", "importDXF")
    if result.status != "ok" and any(name in result.error for name in missing):
        pytest.skip("the FreeCAD SheetMetal addon is not available")
    assert result.status == "ok", result.error
    return workspace


@pytest.mark.freecad
def test_real_sheetmetal_build_serves_auto_flat_pattern(tmp_path):
    workspace = _real_generate(tmp_path, U_CHANNEL)
    flat = read_manifest(workspace / "result.toml")["flat_pattern"]
    assert flat["status"] == "ok" and flat["bend_count"] == 2 and flat["k_factor"] == 0.4
    assert flat["flat_length_mm"] == pytest.approx(130.796, abs=0.25)
    dxf = workspace / flat["dxf"]
    text = dxf.read_text(encoding="utf-8", errors="replace")
    assert "SECTION" in text and "EOF" in text
    with _serving(workspace) as server:
        status, headers, body = _get(server, "/api/flat-pattern/dxf")
    assert status == 200 and body == dxf.read_bytes()
    assert headers["Content-Type"] == "application/dxf"


@pytest.mark.freecad
def test_real_prismatic_build_has_no_flat_pattern(tmp_path):
    workspace = _real_generate(tmp_path, PRISMATIC)
    assert "flat_pattern" not in read_manifest(workspace / "result.toml")
    with _serving(workspace) as server:
        status, _, _ = _get(server, "/api/flat-pattern/dxf")
    assert status == 404
