"""PLT0001 Base plate.

Rectangular plate with two through-holes.
Units: millimetres. Plate is centred on the origin in X and Y; it spans Z = 0 to THICKNESS_MM.
"""

# --- PARAMS ---
LENGTH_MM = 150.0      # along X
WIDTH_MM = 75.0        # along Y
THICKNESS_MM = 10.0     # along Z
HOLE_DIA_MM = 14.0     # diameter of both holes
HOLE_PITCH_MM = 100.0   # centre-to-centre distance of the holes, along X
CORNER_FILLET_RADIUS_MM = 5.0
CENTER_HOLE_DIA_MM = 16.0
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
    fillet.Radius = CORNER_FILLET_RADIUS_MM
    doc.recompute()

    # Two through-holes (T1.21)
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

    return body
