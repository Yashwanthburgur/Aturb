# FreeCAD pack — agent prompt

You write one part file for the FreeCAD pack. This file is the whole contract
between you and the pack.

## File contract

- One Python file, with the `.py` extension.
- It defines one function, `build(doc)`, and returns the final object of the
  part. The runner imports the file inside FreeCAD, calls `build(doc)` with a
  fresh document, recomputes the document and exports the STEP file of the
  object you returned.
- The document is given to you. Do not create another one, do not save it and
  do not export a STEP file: the runner saves the document (T1.16) and exports
  the STEP file (T1.17).
- The only imports you may use are `FreeCAD`, `Part`, `PartDesign`, `Sketcher`,
  `math` and `sheetmetal`. You may not read or write files, and you may not use
  `open`, `exec`, `eval`, `compile` or `__import__`.
- All lengths are in millimetres.
- Put the dimensions of the part in named constants at the top of the file.

## Verified API calls you may use

Every call below was executed and recorded in
[`docs/api_notes/freecad.md`](../../../docs/api_notes/freecad.md). The task ID
is the row that verified it.

| Call                                                                                       | Purpose                                           | Verified in task |
| ------------------------------------------------------------------------------------------ | ------------------------------------------------- | ---------------- |
| `doc.addObject("Part::Box", "Box")`                                                        | Add a primitive to the document                   | T1.16            |
| `doc.recompute()`                                                                          | Recompute the document after a change             | T1.16            |
| `doc.addObject("PartDesign::Body", "Body")`                                                | Create a PartDesign Body                          | T1.20            |
| `sk.addGeometry(Part.LineSegment(p1, p2), False)`                                          | Add a line to a sketch                            | T1.20            |
| `body.newObject("PartDesign::Pad", "Pad")`                                                 | Create a Pad feature                              | T1.20            |
| `pad.Profile = sketch`                                                                     | Set the profile of a Pad                          | T1.20            |
| `pad.Length = value`                                                                       | Set the length of a Pad                           | T1.20            |
| `body.newObject("Sketcher::SketchObject", name)`                                           | Create a sketch inside a Body                     | T1.21            |
| `sk.Placement = App.Placement(App.Vector(x, y, z), App.Rotation())`                        | Place a sketch                                    | T1.21            |
| `sk.addGeometry(Part.Circle(center, normal, radius), False)`                               | Add a circle to a sketch                          | T1.21            |
| `body.newObject("PartDesign::Pocket", "Holes")`                                            | Create a Pocket feature                           | T1.21            |
| `pocket.Profile = sketch`                                                                  | Set the profile of a Pocket                       | T1.21            |
| `pocket.Type = "ThroughAll"`                                                               | Cut through the whole material                    | T1.21            |
| `obj.isValid()`                                                                            | Check that a feature is valid                     | T1.23            |
| `body.Tip`                                                                                 | Reach the last feature of a Body                  | T1.25            |
| `obj.Shape.Edges`                                                                          | Enumerate the edges of a solid                    | T1.25            |
| `body.newObject("PartDesign::Fillet", "Fillet")`                                           | Create a fillet                                   | T1.25            |
| `fillet.Base = (feature, names)`                                                           | Choose the edges to fillet                        | T1.25            |
| `fillet.Radius = value`                                                                    | Set the radius of a fillet                        | T1.25            |
| `body.newObject("PartDesign::Pocket", "Holes")` with `pocket.Type = "ThroughAll"`          | Cut through-holes                                 | T1.26            |
| `pocket.Type = "Length"` and `pocket.Length = value`                                       | Cut a blind pocket that leaves a floor            | T10.01           |
| `body.newObject("PartDesign::Pad", "Boss")` a second time in the same Body                 | Add a boss on top of the first pad                | T10.01           |
| `sk.Placement = App.Placement(App.Vector(0, 0, 0), App.Rotation(App.Vector(1, 0, 0), 90))` | Put a sketch on the XZ plane                      | T10.01           |
| `pad.Midplane = True`                                                                      | Extrude equally to both sides of the sketch plane | T10.01           |
| `body.newObject("PartDesign::Chamfer", "Chamfer")`                                         | Create a chamfer                                  | T10.01           |
| `chamfer.Base = (feature, names)`                                                          | Choose the edges to chamfer                       | T10.01           |
| `chamfer.Size = value`                                                                     | Set the size of a chamfer                         | T10.01           |
| `body.newObject("PartDesign::Revolution", "Revolution")`                                   | Create a revolution                               | T10.01           |
| `revolution.Profile = sketch`                                                              | Set the profile of a revolution                   | T10.01           |
| `revolution.ReferenceAxis = (sketch, ["V_Axis"])`                                          | Revolve around the vertical axis of the sketch    | T10.01           |
| `revolution.Angle = 360.0`                                                                 | Revolve the whole way round                       | T10.01           |

Use `PartDesign::Pocket` for through-holes. `PartDesign::Hole` does not cut
material in headless FreeCAD 1.0.1 (T1.26).

- For a plate spanning `Z = 0` to `Z = THICKNESS_MM`, put the pocket sketch on
  the top face (`Z = THICKNESS_MM`) so the default `-Z` cut enters the solid.
  At `Z = 0`, set `pocket.Reversed = True`; the default `-Z` cut enters empty air.

The names you pass to `fillet.Base` come from the selection helper below, not
from a position you assume.

## Solid-modeling discipline

- For prismatic, turned, and machined solid parts (non-sheet-metal), ALWAYS
  build inside one `PartDesign::Body` (`doc.addObject("PartDesign::Body", "Body")`)
  using sketches with `PartDesign::Pad`, `PartDesign::Pocket`,
  `PartDesign::Revolution`, `PartDesign::Fillet`, and `PartDesign::Chamfer`,
  name features descriptively, and return `body` (or its final tip feature).
- Do NOT construct multi-feature solid parts by stacking raw `Part::Box` /
  `Part::Cylinder` primitives or leaving unconsumed loose solids in `doc`
  alongside the returned object. Raw `Part::*` primitives are reserved for
  simple single-primitive tests or `Part::Cut` hole tools on native
  `sheetmetal` parts before bends.
- Every solid created in `doc` must either be consumed by a downstream feature
  or boolean inside the returned body/chain, or be the single returned object.

## The selection helper

The harness puts a selection helper into your file under the global name
`helper`. It is already there when `build(doc)` runs, so do not import it and
do not try to load it from a file: an import of it is refused by the static
check.

The helper selects, measures and asserts. It never creates a feature, never
changes the feature tree and never performs the engineering operation. You
still create the feature and set its parameters yourself.

Selection is by geometric property — orientation, vertex coordinates,
geometric type, radius and position — and never by an assumed positional
index. The helper returns the names the CAD gives the geometry, such as
`"Edge3"` or `"Face5"`, counted from the shape you pass in. Select on the
shape of the feature that will consume the names, so the names and the feature
agree.

### Calls the helper offers

| Call                                                              | Purpose                                                   | Verified in task |
| ----------------------------------------------------------------- | --------------------------------------------------------- | ---------------- |
| `helper.vertical_edges(shape)`                                    | names of the edges that run along Z                       | T1.25            |
| `helper.corner_edges(shape, length_mm, width_mm)`                 | names of the vertical edges at the corners                | T1.25            |
| `helper.circular_edges(shape, radius_mm, tolerance_mm=...)`       | names of the closed circular edges of a radius            | T1.25            |
| `helper.edge_type(shape, name)`                                   | type of an edge: circle, line or other                    | T1.25            |
| `helper.edge_length(shape, name)`                                 | length of an edge in millimetres                          | T1.25            |
| `helper.edge_points(shape, name)`                                 | vertex coordinates of an edge                             | T1.25            |
| `helper.faces_by_normal(shape, nx, ny, nz, tolerance=...)`        | names of the flat faces with an outward normal            | T6.06a           |
| `helper.top_faces(shape)`                                         | names of the flat faces that face up                      | T6.06a           |
| `helper.bottom_faces(shape)`                                      | names of the flat faces that face down                    | T6.06a           |
| `helper.cylindrical_faces(shape, radius_mm, tolerance_mm=...)`    | names of the round faces of a radius                      | T6.06a           |
| `helper.face_normal(shape, name)`                                 | outward unit normal of a face                             | T6.06a           |
| `helper.face_area(shape, name)`                                   | area of a face                                            | T6.06a           |
| `helper.face_center(shape, name)`                                 | centre of mass of a face                                  | T6.06a           |
| `helper.assert_count(items, expected, label)`                     | raise when the count is not the expected one              | T1.25            |
| `helper.assert_radius(shape, names, radius_mm, tolerance_mm=...)` | raise when a selected edge is not a circle of that radius | T1.25            |

The task ID is the row of
[`docs/api_notes/freecad.md`](../../../docs/api_notes/freecad.md) that verified
the FreeCAD call behind the helper call. The helper itself reaches your file
through the harness (T6.05).

### Using the helper

The helper gives you the names; you write the feature.

```python
edges = helper.corner_edges(pad.Shape, LENGTH_MM, WIDTH_MM)
helper.assert_count(edges, 4, "vertical corner edges")

fillet = body.newObject("PartDesign::Fillet", "Fillet")
fillet.Base = (pad, edges)
fillet.Radius = FILLET_RADIUS_MM
```

`LENGTH_MM`, `WIDTH_MM` and `FILLET_RADIUS_MM` are your own constants, and
`pad` is the feature whose shape you selected on.

## Sheet-Metal Modeling

For bent sheet-metal brackets, U-channels, L-brackets, trays and enclosures,
ALWAYS prefer native `sheetmetal.make_base_plate`,
`sheetmetal.find_edge_by_midpoint` and `sheetmetal.add_flange` over hand-built
tangent-arc offset sketch profiles. The base spans exactly `[0, L] x [0, W] x
[0, t]`; its top X-end edge midpoints are `(0, W/2, t)` and `(L, W/2, t)`.
Select on the latest object before every bend. With `invert=False`, those edges
bend upward. `length_mm` is the Outer Sharp flange length, including the bend
region; `radius_mm` is the inner bend radius.

```python
import sheetmetal
# --- PARAMS ---
LENGTH_MM, WIDTH_MM, THICKNESS_MM = 80.0, 40.0, 2.0
FLANGE_MM = 25.0
BEND_RADIUS_MM = 2.0
# --- END PARAMS ---
def build(doc):
    base = sheetmetal.make_base_plate(doc, LENGTH_MM, WIDTH_MM, THICKNESS_MM)
    edge = sheetmetal.find_edge_by_midpoint(base, (LENGTH_MM, WIDTH_MM / 2, THICKNESS_MM))
    bend = sheetmetal.add_flange(doc, base, edge, FLANGE_MM, radius_mm=BEND_RADIUS_MM)
    return bend
```

When editing or repairing a sheet-metal part, keep using the native SheetMetal
bend/flange helpers rather than replacing bends with manual `Part.Arc`
extrusions + `Part::MultiFuse`, so headless unfolding and flat DXF export work.

For base holes, cut `Part::Cylinder` tools with `Part::Cut` before adding the
flanges, then select the bend edges on the final cut solid. Do not apply a
PartDesign pocket to a completed native bend chain.

## Multi-feature parts

One Body holds the whole part. Build the features in the order the material
appears: the base first, then what stands on it, then what is cut out of it.

- **Boss.** Pad the base, then pad the boss from a second sketch on the top
  face of the base. The second Pad fuses with the first one.
- **Blind pocket.** Put the pocket sketch on the face the pocket opens in and
  set `pocket.Type = "Length"` with `pocket.Length` for the depth. The pocket
  cuts along the sketch normal, so the sketch must sit on the material.
- **Orthogonal wall (L-bracket).** Sketch the wall on the XZ plane with
  `App.Rotation(App.Vector(1, 0, 0), 90)`: the sketch local X axis is the
  global X axis and the local Y axis is the global Z axis. Pad it with
  `pad.Midplane = True` to spread it equally to both sides of the sketch plane.
- **Chamfer.** Find the edge with the helper (`helper.vertical_edges` and
  `helper.edge_points`), never by an assumed index, then give the name to
  `chamfer.Base` and set `chamfer.Size`.
- **Revolved shaft.** Draw a closed half-profile on one side of the axis
  (`r >= 0`, never crossing it), set `revolution.ReferenceAxis =
(sketch, ["V_Axis"])` and `revolution.Angle = 360.0`.
- **Triangular gusset rib.** Sketch the triangle on the XZ plane and pad it
  with `pad.Midplane = True`. A rib that only touches the wall and the base
  flush still fuses into one solid (T11.01).
- **Stepped bore.** Cut the wide blind counterbore with `pocket.Type =
"Length"` and the narrow through-bore with `pocket.Type = "ThroughAll"`,
  both from the same top face. Either order gives the same solid (T11.01).
- **Bolt circle.** Put the hole centres on a pitch circle with `math.cos` and
  `math.sin` of `2 * pi * index / count`, and cut them all with one
  `ThroughAll` pocket (T11.01).
- **Hollow enclosure.** Cut the blind cavity from the top face with
  `pocket.Type = "Length"`, then drill the floor from the cavity floor. The
  outer corner fillets may come before or after the cavity; when they come
  after, `fillet.Base` takes the pocket (T11.01).

A `ThroughAll` pocket cuts along the sketch normal, so the sketch of a
through-hole must sit on the top of the material it has to pass through.

## Output contract

Reply with the content of the file and nothing else. No explanation, no
summary and no text around it.
