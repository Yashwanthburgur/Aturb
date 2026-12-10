"""Real-FreeCAD integration tests for incremental construction."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.construct import construct_part
from aturb.agent.types import ModelResponse
from aturb.config import active_pack, load_config, timeout_s
from aturb.packs import default_packs_root, discover, load_runner
from aturb.verify.step import load_step

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
pytestmark = pytest.mark.freecad

PLAN_JSON = json.dumps({
    "summary": "plate, holes, pocket",
    "steps": [
        {"title": "plate", "instruction": "build an 80 x 50 x 6 mm plate",
         "verify_focus": "one solid"},
        {"title": "holes", "instruction": "add two 8 mm through-holes",
         "verify_focus": "two holes"},
        {"title": "pocket", "instruction": "add a centered 20 x 14 mm through-pocket",
         "verify_focus": "pocket"},
    ],
})
PLAN_TWO_JSON = json.dumps({
    "summary": "plate then broken step",
    "steps": [
        {"title": "plate", "instruction": "build an 80 x 50 x 6 mm plate",
         "verify_focus": "one solid"},
        {"title": "broken", "instruction": "this step must not verify",
         "verify_focus": "failure"},
    ],
})

BASE = '''"""Mounting plate. Units: millimetres."""
# --- PARAMS ---
LENGTH_MM = 80.0
WIDTH_MM = 50.0
THICKNESS_MM = 6.0
# --- END PARAMS ---


def build(doc):
    import FreeCAD as App
    import Part

    body = doc.addObject("PartDesign::Body", "Body")
    sketch = body.newObject("Sketcher::SketchObject", "PlateSketch")
    x, y = LENGTH_MM / 2, WIDTH_MM / 2
    points = [App.Vector(-x, -y, 0), App.Vector(x, -y, 0),
              App.Vector(x, y, 0), App.Vector(-x, y, 0)]
    for index in range(4):
        sketch.addGeometry(
            Part.LineSegment(points[index], points[(index + 1) % 4]), False)
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sketch
    pad.Length = THICKNESS_MM
'''

HOLES = '''    hole_sketch = body.newObject("Sketcher::SketchObject", "HoleSketch")
    hole_sketch.Placement = App.Placement(
        App.Vector(0, 0, THICKNESS_MM), App.Rotation())
    for x in (-20.0, 20.0):
        hole_sketch.addGeometry(Part.Circle(
            App.Vector(x, 0, THICKNESS_MM), App.Vector(0, 0, 1), 4.0), False)
    holes = body.newObject("PartDesign::Pocket", "Holes")
    holes.Profile = hole_sketch
    holes.Type = "ThroughAll"
'''

POCKET = '''    pocket_sketch = body.newObject("Sketcher::SketchObject", "PocketSketch")
    pocket_sketch.Placement = App.Placement(
        App.Vector(0, 0, THICKNESS_MM), App.Rotation())
    x, y = 10.0, 7.0
    points = [App.Vector(-x, -y, THICKNESS_MM), App.Vector(x, -y, THICKNESS_MM),
              App.Vector(x, y, THICKNESS_MM), App.Vector(-x, y, THICKNESS_MM)]
    for index in range(4):
        pocket_sketch.addGeometry(
            Part.LineSegment(points[index], points[(index + 1) % 4]), False)
    pocket = body.newObject("PartDesign::Pocket", "Pocket")
    pocket.Profile = pocket_sketch
    pocket.Type = "ThroughAll"
'''

STEP1 = BASE + "    return body\n"
STEP2 = BASE + HOLES + "    return body\n"
STEP3 = BASE + HOLES + POCKET + "    return body\n"
BROKEN = "def build(doc):\n    return (\n"


class _Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


def _backend():
    if not LOCAL_CONFIG.is_file():
        pytest.skip("the local FreeCAD configuration is not on this machine")
    cfg = load_config(LOCAL_CONFIG)
    name = active_pack(cfg)
    cmd = cfg.get("packs", {}).get("freecad", {}).get("cmd", "")
    if name != "freecad" or not cmd or not Path(cmd).is_file():
        pytest.skip("the configured FreeCAD executable is not available")
    root = default_packs_root()
    manifests = discover(root)
    return load_runner(name, cfg, root), manifests[name], timeout_s(cfg)


def _settings():
    return agent_settings({"agent": {"model": "fake", "max_attempts": 1}})


def test_three_step_real_freecad_build_and_root_manifest_sync(tmp_path):
    runner, pack, seconds = _backend()
    client = _Client([PLAN_JSON, STEP1, STEP2, STEP3])
    workspace = tmp_path / "ws"
    result = construct_part("build a mounting plate", "part0001", workspace, client,
                            runner, _settings(), pack, timeout_s=seconds,
                            render_views=False)
    assert result.passed and result.steps_completed == 3
    assert result.active_revision == "r0003"
    assert (workspace / "plan.toml").is_file()
    assert (workspace / "construct_result.toml").is_file()
    with (workspace / "construct_result.toml").open("rb") as handle:
        assert tomllib.load(handle)["passed"] is True
    root = tomllib.loads(
        (workspace / "result.toml").read_text(encoding="utf-8"))
    active_dir = workspace / "revisions" / "r0003"
    active = tomllib.loads(
        (active_dir / "result.toml").read_text(encoding="utf-8"))
    assert root["prompt_version"] == active["prompt_version"]
    assert root["is_valid"] and root["is_single_solid"]
    assert root["hole_count"] >= 2
    assert root["volume"] < 24000.0
    model = load_step(workspace / root["step_file"])
    assert model.is_valid and model.is_single_solid
    assert model.volume < 24000.0


def test_mid_build_failure_preserves_verified_r0001(tmp_path):
    runner, pack, seconds = _backend()
    client = _Client([PLAN_TWO_JSON, STEP1, BROKEN])
    workspace = tmp_path / "ws"
    result = construct_part("build a mounting plate", "part0001", workspace, client,
                            runner, _settings(), pack, timeout_s=seconds,
                            render_views=False)
    assert not result.passed and result.steps_completed == 1
    assert result.failed_step == "step_02" and result.active_revision == "r0001"
    revision = workspace / "revisions" / "r0001"
    manifest = tomllib.loads(
        (revision / "result.toml").read_text(encoding="utf-8"))
    assert manifest["status"] == "ok"
    model = load_step(revision / manifest["step_file"])
    assert model.is_valid and model.is_single_solid
