# SheetMetal — verified headless API

Verified on FreeCAD 1.0.1 (build 39285 Git, 2025-05-14) with the SheetMetal
addon cloned from `https://github.com/shaise/FreeCAD_SheetMetal`.

- Addon commit: `fdb37c35780a9544238ad12448953fc1098a48d7`
- Addon package version: `0.8.30` (`package.xml`)
- Install path: `C:\Users\Yashwanth\AppData\Roaming\FreeCAD\Mod\SheetMetal`
- Runner: `freecadcmd.exe <script.py>` from `aturb.local.toml`

Only calls below were actually executed headless. No GUI selection or
`FreeCADGui` calls are needed for this path.

## Imports

| Import                   | Result                                                                               |
| ------------------------ | ------------------------------------------------------------------------------------ |
| `SheetMetalTools`        | OK                                                                                   |
| `SheetMetalCmd`          | OK; its top-level `from PySide import QtCore, QtGui` works in `freecadcmd.exe`       |
| `SheetMetalBaseShapeCmd` | OK                                                                                   |
| `SheetMetalUnfolder`     | OK                                                                                   |
| `SheetMetalUnfoldCmd`    | OK; prints a warning that networkx is missing and the new unfolder is unavailable    |
| `SheetMetalNewUnfolder`  | Fails with `NameError: name 'nx' is not defined` because `networkx` is not installed |
| `networkx`               | Missing (`ModuleNotFoundError`)                                                      |
| `importDXF`              | OK                                                                                   |

The old V1 unfolder is therefore used. This is a working headless fallback,
not a blocker for bend, unfold, or DXF export.

## Base shape and bend properties

`SMBaseShape` is assigned to a `Part::FeaturePython` object and its properties
are set directly before `doc.recompute()`:

```python
base = doc.addObject("Part::FeaturePython", "BaseShape")
SMBaseShape(base)
base.shapeType = "U-Shape"
base.thickness = 2.0
base.radius = 2.0
base.width = 60.0
base.length = 40.0
base.height = 20.0
base.flangeWidth = 5.0
base.fillGaps = True
base.originLoc = "0,0"
doc.recompute()
```

This produces one valid solid with bent bounding box 40 x 60 x 20 mm.

For explicit wall bends (`SMBendWall` in `SheetMetalCmd.py`), the verified
property names are:

- Bend angle: `angle` (`App::PropertyAngle`)
- Inner bend radius: `radius` (`App::PropertyLength`)
- Flange length: `length` (`App::PropertyLength`)
- Manual ANSI K-factor: `kfactor` (`App::PropertyFloatConstraint`)

For the unfold object (`SMUnfold` in `SheetMetalUnfoldCmd.py`), the manual
K-factor property is `KFactor` and the standard selector is
`KFactorStandard = "ansi"`.

## Explicit wall bends and chained flanges

The headless wall-bend proxy was executed with a `Part::Box` base and a
geometrically selected edge, with no GUI selection:

```python
from SheetMetalCmd import SMBendWall
bend = doc.addObject("Part::FeaturePython", "Bend")
SMBendWall(bend, base, [edge_name])
bend.LengthSpec = "Outer Sharp"
bend.length = 25.0
bend.angle = 90.0
bend.radius = 2.0
bend.invert = False
doc.recompute()
```

For a base spanning `[0, L] x [0, W] x [0, t]`, the top X-end edge midpoints
are `(0, W/2, t)` and `(L, W/2, t)`. With `invert = False`, both produce upward
walls. Outer Sharp length includes the bend region. For `n` chained 90-degree
bends along X with equal `R` and `t`, the verified blank length is:

```text
L + sum(outer_sharp_flange_lengths) - n * (R + t) + n * bend_allowance
```

This held to floating-point precision for one, two, and three bends. A third
outward lip chained to the left wall also unfolded when attached to its outer
top edge. Two `Part::Cut` through-holes made before the bends survived native
V1 unfolding and DXF export.

## Unfold and DXF calls

The unfold reference is the largest top base face (observed as `Face3` for
this U-shape). It is selected geometrically, not by GUI selection:

```python
unfold = doc.addObject("Part::FeaturePython", "Unfold")
SMUnfold(unfold, base, [face_name])
unfold.KFactor = 0.5
unfold.KFactorStandard = "ansi"
unfold.GenerateSketch = True
doc.recompute()
```

The old unfolder prints `Using V1 unfolding system` and returns one valid
flat solid plus one sketch (`Unfold_Sketch`). DXF export is:

```python
importDXF.export(sketches, dxf_path)
```

The resulting DXF is non-empty and contains `SECTION` and `EOF` markers.

## Analytical flat-length check

For the U-shape above, with `t = 2.0`, `R = 2.0`, `K = 0.50`, and two 90 deg
bends:

- Bend compensation per side: `t + R = 4.0 mm`
- Base straight length: `60 - 2 * 4 = 52.0 mm`
- Flange straight length per side: `20 - 4 = 16.0 mm`
- Bend allowance per bend: `(R + K * t) * pi/2 = 4.71238898038469 mm`
- Expected flat width: `52 + 2 * 16 + 2 * 4.71238898038469 = 93.42477796076938 mm`

Measured unfolded bounding box: 40 x 93.42477796076938 x 2 mm. The flat-width
delta from the analytical K = 0.50 target is 0.000000 mm to six decimals.

## Headless gotchas

- `networkx` is not installed, so `SheetMetalNewUnfolder` is unavailable.
  `SheetMetalUnfoldCmd` falls back to the old V1 unfolder successfully.
- `SheetMetalCmd` imports `PySide` at module import time, but this works in
  `freecadcmd.exe`; no `FreeCADGui` call is required for the verified path.
- `base.Shape.exportStep(...)`, `flat.exportStep(...)`, and
  `importDXF.export(...)` all work headless. Check output files for existence
  and non-zero size rather than relying on the process exit code alone.
