"""HUB0001 Flanged hub with a bolt circle, a stepped bore and a gusset rib.

Units: millimetres. The flange and the hub are centred on the origin in X and Y.
The through-bore is cut before the counterbore; the other order gives the same solid.
"""

# --- PARAMS ---
FLANGE_DIAMETER_MM = 80.0
FLANGE_THICKNESS_MM = 10.0
HUB_DIAMETER_MM = 40.0
HUB_HEIGHT_MM = 20.0
COUNTERBORE_DIAMETER_MM = 18.0
COUNTERBORE_DEPTH_MM = 8.0
BORE_DIAMETER_MM = 15.0
BOLT_HOLE_DIAMETER_MM = 8.0
BOLT_CIRCLE_RADIUS_MM = 30.0
BOLT_HOLE_COUNT = 4
FLANGE_FILLET_RADIUS_MM = 2.0
HUB_CHAMFER_SIZE_MM = 1.5
BOLT_CBORE_DIA_MM = 12.0
BOLT_CBORE_DEPTH_MM = 3.0
BOSS_DIAMETER_MM = 20.0
BOSS_HEIGHT_MM = 8.0
RIB_RUN_MM = 20.0
RIB_HEIGHT_MM = 18.0
RIB_THICKNESS_MM = 6.0
# --- END PARAMS ---


def build(doc):
    """Build the part in the given document and return the final object."""
    import math

    import FreeCAD as App
    import Part

    body = doc.addObject("PartDesign::Body", "Body")

    flange_sketch = body.newObject("Sketcher::SketchObject", "FlangeSketch")
    flange_sketch.addGeometry(Part.Circle(
        App.Vector(0, 0, 0), App.Vector(0, 0, 1), FLANGE_DIAMETER_MM / 2), False)
    flange = body.newObject("PartDesign::Pad", "FlangePad")
    flange.Profile = flange_sketch
    flange.Length = FLANGE_THICKNESS_MM
    doc.recompute()

    # The top outer circular edge of the flange is selected by its geometry,
    # never by an assumed index (ADR-0007). The helper only selects and asserts;
    # the fillet feature is created here.
    names = []
    for name in helper.circular_edges(flange.Shape, FLANGE_DIAMETER_MM / 2):  # noqa: F821
        points = helper.edge_points(flange.Shape, name)  # noqa: F821
        if all(abs(z - FLANGE_THICKNESS_MM) < 1e-6 for _, _, z in points):
            names.append(name)
    helper.assert_count(names, 1, "flange top outer circular edge")  # noqa: F821
    fillet = body.newObject("PartDesign::Fillet", "FlangeFillet")
    fillet.Base = (flange, names)
    fillet.Radius = FLANGE_FILLET_RADIUS_MM
    doc.recompute()

    hub_sketch = body.newObject("Sketcher::SketchObject", "HubSketch")
    hub_sketch.Placement = App.Placement(
        App.Vector(0, 0, FLANGE_THICKNESS_MM), App.Rotation())
    hub_sketch.addGeometry(Part.Circle(
        App.Vector(0, 0, 0), App.Vector(0, 0, 1), HUB_DIAMETER_MM / 2), False)
    hub = body.newObject("PartDesign::Pad", "HubPad")
    hub.Profile = hub_sketch
    hub.Length = HUB_HEIGHT_MM
    doc.recompute()

    # The top outer circular edge of the hub is selected by its geometry, never
    # by an assumed index (ADR-0007). The helper only selects and asserts; the
    # chamfer feature is created here.
    top_z = FLANGE_THICKNESS_MM + HUB_HEIGHT_MM
    names = []
    for name in helper.circular_edges(hub.Shape, HUB_DIAMETER_MM / 2):  # noqa: F821
        points = helper.edge_points(hub.Shape, name)  # noqa: F821
        if all(abs(z - top_z) < 1e-6 for _, _, z in points):
            names.append(name)
    helper.assert_count(names, 1, "hub top outer circular edge")  # noqa: F821
    chamfer = body.newObject("PartDesign::Chamfer", "HubChamfer")
    chamfer.Base = (hub, names)
    chamfer.Size = HUB_CHAMFER_SIZE_MM
    doc.recompute()

    boss_sketch = body.newObject("Sketcher::SketchObject", "BossSketch")
    boss_sketch.Placement = App.Placement(
        App.Vector(0, 0, top_z), App.Rotation())
    boss_sketch.addGeometry(Part.Circle(
        App.Vector(0, 0, 0), App.Vector(0, 0, 1), BOSS_DIAMETER_MM / 2), False)
    boss = body.newObject("PartDesign::Pad", "BossPad")
    boss.Profile = boss_sketch
    boss.Length = BOSS_HEIGHT_MM
    doc.recompute()

    # A triangular gusset rib on the flange top, from the hub outward (T11.01).
    # The rib runs at 45 degrees in plan, between the four bolt holes, so it
    # never cuts one of them.
    rib_sketch = body.newObject("Sketcher::SketchObject", "RibSketch")
    rib_sketch.Placement = App.Placement(
        App.Vector(0, 0, 0),
        App.Rotation(App.Vector(0, 0, 1), 45)
        * App.Rotation(App.Vector(1, 0, 0), 90))
    z0 = FLANGE_THICKNESS_MM
    rpts = [App.Vector(HUB_DIAMETER_MM / 2, z0, 0),
            App.Vector(HUB_DIAMETER_MM / 2 + RIB_RUN_MM, z0, 0),
            App.Vector(HUB_DIAMETER_MM / 2, z0 + RIB_HEIGHT_MM, 0)]
    for i in range(3):
        rib_sketch.addGeometry(Part.LineSegment(
            rpts[i], rpts[(i + 1) % 3]), False)
    rib = body.newObject("PartDesign::Pad", "RibPad")
    rib.Profile = rib_sketch
    rib.Length = RIB_THICKNESS_MM
    rib.Midplane = True
    doc.recompute()

    bolt_sketch = body.newObject("Sketcher::SketchObject", "BoltHoleSketch")
    bolt_sketch.Placement = App.Placement(
        App.Vector(0, 0, FLANGE_THICKNESS_MM), App.Rotation())
    for index in range(BOLT_HOLE_COUNT):
        angle = 2.0 * math.pi * index / BOLT_HOLE_COUNT
        bolt_sketch.addGeometry(Part.Circle(
            App.Vector(BOLT_CIRCLE_RADIUS_MM * math.cos(angle),
                       BOLT_CIRCLE_RADIUS_MM * math.sin(angle), 0),
            App.Vector(0, 0, 1), BOLT_HOLE_DIAMETER_MM / 2), False)
    bolt_holes = body.newObject("PartDesign::Pocket", "BoltHoles")
    bolt_holes.Profile = bolt_sketch
    bolt_holes.Type = "ThroughAll"
    doc.recompute()

    # The top circular edges of the bolt holes are selected by their geometry,
    # never by an assumed index (ADR-0007). The helper only selects and asserts;
    # the counterbore feature is created here.
    bolt_edges = []
    for name in helper.circular_edges(body.Tip.Shape, BOLT_HOLE_DIAMETER_MM / 2):  # noqa: F821
        points = helper.edge_points(body.Tip.Shape, name)  # noqa: F821
        if all(abs(z - FLANGE_THICKNESS_MM) < 1e-6 for _, _, z in points):
            bolt_edges.append(name)
    helper.assert_count(bolt_edges, BOLT_HOLE_COUNT, "bolt-hole top circular edges")  # noqa: F821

    bolt_cbore_sketch = body.newObject(
        "Sketcher::SketchObject", "BoltCounterboreSketch")
    bolt_cbore_sketch.Placement = App.Placement(
        App.Vector(0, 0, FLANGE_THICKNESS_MM), App.Rotation())
    for index in range(BOLT_HOLE_COUNT):
        angle = 2.0 * math.pi * index / BOLT_HOLE_COUNT
        bolt_cbore_sketch.addGeometry(Part.Circle(
            App.Vector(BOLT_CIRCLE_RADIUS_MM * math.cos(angle),
                       BOLT_CIRCLE_RADIUS_MM * math.sin(angle), 0),
            App.Vector(0, 0, 1), BOLT_CBORE_DIA_MM / 2), False)
    bolt_cbore = body.newObject("PartDesign::Pocket", "BoltCounterbore")
    bolt_cbore.Profile = bolt_cbore_sketch
    bolt_cbore.Type = "Length"
    bolt_cbore.Length = BOLT_CBORE_DEPTH_MM
    doc.recompute()

    bore_sketch = body.newObject("Sketcher::SketchObject", "BoreSketch")
    bore_sketch.Placement = App.Placement(
        App.Vector(0, 0, top_z + BOSS_HEIGHT_MM), App.Rotation())
    bore_sketch.addGeometry(Part.Circle(
        App.Vector(0, 0, 0), App.Vector(0, 0, 1), BORE_DIAMETER_MM / 2), False)
    bore = body.newObject("PartDesign::Pocket", "CentralBore")
    bore.Profile = bore_sketch
    bore.Type = "ThroughAll"
    doc.recompute()

    cbore_sketch = body.newObject(
        "Sketcher::SketchObject", "CounterboreSketch")
    cbore_sketch.Placement = App.Placement(
        App.Vector(0, 0, top_z + BOSS_HEIGHT_MM), App.Rotation())
    cbore_sketch.addGeometry(Part.Circle(
        App.Vector(0, 0, 0), App.Vector(0, 0, 1), COUNTERBORE_DIAMETER_MM / 2), False)
    cbore = body.newObject("PartDesign::Pocket", "Counterbore")
    cbore.Profile = cbore_sketch
    cbore.Type = "Length"
    cbore.Length = COUNTERBORE_DEPTH_MM + BOSS_HEIGHT_MM
    doc.recompute()

    return body
