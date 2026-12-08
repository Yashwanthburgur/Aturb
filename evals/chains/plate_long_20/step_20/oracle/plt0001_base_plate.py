"""PLT0001 Base plate with a central through-hole, a corner fillet and counterbores.

Rectangular plate with two outer through-holes, a central through-hole, a
fillet on the four outer vertical corners and a counterbore on each outer hole.
Units: millimetres. Plate is centred on the origin in X and Y; it spans Z = 0 to THICKNESS_MM.
"""

# --- PARAMS ---
LENGTH_MM = 140.0      # along X
WIDTH_MM = 60.0        # along Y
THICKNESS_MM = 5.0     # along Z
HOLE_DIA_MM = 8.0      # diameter of both outer holes
HOLE_PITCH_MM = 80.0   # centre-to-centre distance of the outer holes, along X
CENTER_HOLE_DIA_MM = 14.0  # diameter of the central through-hole
FILLET_RADIUS_MM = 3.0  # radius of the fillet on the outer vertical corners
COUNTERBORE_DIA_MM = 16.0  # diameter of the counterbore on each outer hole
COUNTERBORE_DEPTH_MM = 4.0  # depth of the counterbore on each outer hole
# --- END PARAMS ---


def build(doc):
    """Build the part in the given document and return the final object."""
    import FreeCAD as App
    import Part

    def _rect_sketch(body, name, length, width):
        sk = body.newObject("Sketcher::SketchObject", name)
        x, y = length / 2, width / 2
        pts = [App.Vector(-x, -y, 0), App.Vector(x, -y, 0),
               App.Vector(x, y, 0), App.Vector(-x, y, 0)]
        for i in range(4):
            sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
        return sk

    body = doc.addObject("PartDesign::Body", "Body")
    sk = _rect_sketch(body, "PlateSketch", LENGTH_MM, WIDTH_MM)
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sk
    pad.Length = THICKNESS_MM
    doc.recompute()

    # The four vertical outer corners of the plate are selected by their
    # geometry, never by an assumed index (ADR-0007). The helper only selects
    # and asserts; the fillet feature is created here.
    corner_names = helper.corner_edges(  # noqa: F821
        pad.Shape, LENGTH_MM, WIDTH_MM)
    helper.assert_count(corner_names, 4, "outer vertical corner edges")  # noqa: F821
    fillet = body.newObject("PartDesign::Fillet", "CornerFillet")
    fillet.Base = (pad, corner_names)
    fillet.Radius = FILLET_RADIUS_MM
    doc.recompute()

    # Two outer through-holes and a central through-hole (T1.21)
    hs = body.newObject("Sketcher::SketchObject", "HoleSketch")
    hs.Placement = App.Placement(App.Vector(
        0, 0, THICKNESS_MM), App.Rotation())
    for x in (-HOLE_PITCH_MM / 2, HOLE_PITCH_MM / 2):
        hs.addGeometry(Part.Circle(App.Vector(x, 0, 0),
                       App.Vector(0, 0, 1), HOLE_DIA_MM / 2), False)
    hs.addGeometry(Part.Circle(App.Vector(0, 0, 0),
                   App.Vector(0, 0, 1), CENTER_HOLE_DIA_MM / 2), False)
    pocket = body.newObject("PartDesign::Pocket", "Holes")
    pocket.Profile = hs
    pocket.Type = "ThroughAll"
    doc.recompute()

    # The two outer through-hole top circular edges are selected by their
    # geometry, never by an assumed index (ADR-0007). The helper only selects
    # and asserts; the counterbore feature is created here.
    hole_edges = []
    for name in helper.circular_edges(body.Tip.Shape, HOLE_DIA_MM / 2):  # noqa: F821
        points = helper.edge_points(body.Tip.Shape, name)  # noqa: F821
        if all(abs(z - THICKNESS_MM) < 1e-6 for _, _, z in points):
            hole_edges.append(name)
    helper.assert_count(hole_edges, 2, "outer through-hole top circular edges")  # noqa: F821

    cbore_sketch = body.newObject(
        "Sketcher::SketchObject", "CounterboreSketch")
    cbore_sketch.Placement = App.Placement(
        App.Vector(0, 0, THICKNESS_MM), App.Rotation())
    for x in (-HOLE_PITCH_MM / 2, HOLE_PITCH_MM / 2):
        cbore_sketch.addGeometry(Part.Circle(
            App.Vector(x, 0, 0), App.Vector(0, 0, 1),
            COUNTERBORE_DIA_MM / 2), False)
    cbore = body.newObject("PartDesign::Pocket", "Counterbore")
    cbore.Profile = cbore_sketch
    cbore.Type = "Length"
    cbore.Length = COUNTERBORE_DEPTH_MM
    doc.recompute()

    return body
