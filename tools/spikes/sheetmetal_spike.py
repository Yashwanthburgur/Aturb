"""Spike D: headless SheetMetal bend, unfold, and DXF export.

Builds a two-bend U-shaped sheet-metal part with the SheetMetal addon,
unfolds it with the old (non-networkx) unfolder, and exports STEP and DXF.

Usage:
    uv run python tools/spikes/sheetmetal_spike.py <out_dir>
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from aturb.verify.step import load_step

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"

THICKNESS_MM = 2.0
BEND_RADIUS_MM = 2.0
K_FACTOR = 0.50  # starting default
BASE_WIDTH_MM = 60.0
BASE_LENGTH_MM = 40.0
FLANGE_HEIGHT_MM = 20.0
FLANGE_WIDTH_MM = 5.0
TOLERANCE_MM = 1e-6  # starting default
FREECAD_TIMEOUT_S = 120  # starting default


def _freecad_cmd() -> str:
    with LOCAL_CONFIG.open("rb") as handle:
        config = tomllib.load(handle)
    return str(config["packs"]["freecad"]["cmd"])


def _freecad_script(out_dir: Path) -> str:
    return f'''import os

import FreeCAD as App
import importDXF
from SheetMetalBaseShapeCmd import SMBaseShape
from SheetMetalUnfoldCmd import SMUnfold

OUT_DIR = {json.dumps(str(out_dir))}
os.makedirs(OUT_DIR, exist_ok=True)

doc = App.newDocument("SheetMetalSpike")
base = doc.addObject("Part::FeaturePython", "BaseShape")
SMBaseShape(base)
base.shapeType = "U-Shape"
base.thickness = {THICKNESS_MM}
base.radius = {BEND_RADIUS_MM}
base.width = {BASE_WIDTH_MM}
base.length = {BASE_LENGTH_MM}
base.height = {FLANGE_HEIGHT_MM}
base.flangeWidth = {FLANGE_WIDTH_MM}
base.fillGaps = True
base.originLoc = "0,0"
doc.recompute()

bent_path = os.path.join(OUT_DIR, "bent.step")
base.Shape.exportStep(bent_path)
bb = base.Shape.BoundBox
print("BENT_BBOX", bb.XLength, bb.YLength, bb.ZLength)
print("BENT_SOLIDS", len(base.Shape.Solids), "VALID", base.Shape.isValid())

candidates = []
for index, face in enumerate(base.Shape.Faces):
    normal = face.normalAt(0, 0)
    center = face.CenterOfGravity
    if normal.z > 0.999 and abs(center.z - {THICKNESS_MM}) < 1e-6:
        candidates.append((face.Area, index + 1))
if not candidates:
    raise RuntimeError("no top base face found for unfold")
face_name = "Face" + str(max(candidates)[1])
print("UNFOLD_REFERENCE", face_name)

unfold = doc.addObject("Part::FeaturePython", "Unfold")
SMUnfold(unfold, base, [face_name])
unfold.KFactor = {K_FACTOR}
unfold.KFactorStandard = "ansi"
unfold.GenerateSketch = True
doc.recompute()
print("UNFOLD_STATE", unfold.State)

flat = unfold.Shape
if flat.isNull():
    raise RuntimeError("unfold produced a null shape")
flat_path = os.path.join(OUT_DIR, "flat.step")
flat.exportStep(flat_path)
bb = flat.BoundBox
print("FLAT_BBOX", bb.XLength, bb.YLength, bb.ZLength)

sketches = [doc.getObject(name) for name in unfold.UnfoldSketches]
sketches = [sketch for sketch in sketches if sketch is not None]
dxf_path = os.path.join(OUT_DIR, "flat.dxf")
if sketches:
    importDXF.export(sketches, dxf_path)
else:
    importDXF.export([unfold], dxf_path)
print("DXF_WRITTEN", os.path.isfile(dxf_path),
      os.path.getsize(dxf_path) if os.path.isfile(dxf_path) else 0)
App.closeDocument(doc.Name)
'''


def _bbox_size(model) -> list[float]:
    size = model.bbox_size
    return [size.X, size.Y, size.Z]


def _expected_flat_width() -> float:
    bend_compensation = THICKNESS_MM + BEND_RADIUS_MM
    base_straight = BASE_WIDTH_MM - 2.0 * bend_compensation
    flange_straight = FLANGE_HEIGHT_MM - bend_compensation
    allowance = (BEND_RADIUS_MM + K_FACTOR * THICKNESS_MM) * math.pi / 2.0
    return base_straight + 2.0 * flange_straight + 2.0 * allowance


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: sheetmetal_spike.py <out_dir>", file=sys.stderr)
        return 2
    out_dir = Path(argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as temp_dir:
        script_path = Path(temp_dir) / "sheetmetal_spike_freecad.py"
        script_path.write_text(_freecad_script(out_dir), encoding="utf-8")
        proc = subprocess.run(
            [_freecad_cmd(), str(script_path)],
            capture_output=True,
            text=True,
            timeout=FREECAD_TIMEOUT_S,
            check=False,
        )

    print("freecad_returncode:", proc.returncode)
    for line in proc.stdout.splitlines():
        if line.startswith(("BENT_", "FLAT_", "UNFOLD_", "DXF_")):
            print(line)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        return 1

    bent_path = out_dir / "bent.step"
    flat_path = out_dir / "flat.step"
    dxf_path = out_dir / "flat.dxf"
    for path in (bent_path, flat_path, dxf_path):
        if not path.is_file() or path.stat().st_size == 0:
            print(f"missing or empty output: {path}", file=sys.stderr)
            return 1

    bent = load_step(bent_path)
    flat = load_step(flat_path)
    bent_bbox = _bbox_size(bent)
    flat_bbox = _bbox_size(flat)
    expected = _expected_flat_width()
    delta = flat_bbox[1] - expected
    bent_ok = bent.is_single_solid and bent.is_valid

    print("bent_bbox_mm:", [round(value, 6) for value in bent_bbox])
    print("flat_bbox_mm:", [round(value, 6) for value in flat_bbox])
    print("analytical_flat_width_mm:", round(expected, 6))
    print("flat_width_delta_mm:", round(delta, 6))
    print("bent_valid_single_solid:", bent_ok)

    dxf_text = dxf_path.read_text(encoding="utf-8", errors="replace")
    dxf_ok = "SECTION" in dxf_text and "EOF" in dxf_text
    print("dxf_export_ok:", dxf_ok, "bytes:", dxf_path.stat().st_size)

    ok = bent_ok and dxf_ok and abs(delta) <= TOLERANCE_MM
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
