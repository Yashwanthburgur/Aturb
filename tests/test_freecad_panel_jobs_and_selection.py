"""Offline tests for the panel job client and the selection descriptors."""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from pathlib import Path

import pytest

from aturb.agent.cancel import check_cancelled
from clients.freecad_panel.api_client import AturbApiError, AturbClient
from clients.freecad_panel.selection_context import (
    attach_selection_context,
    capture_active_selection,
    collect_selection_descriptors,
    describe_subobject,
    format_selection_context,
)
from clients.viewer.server import create_server, serve_in_thread
from clients.viewer.workspace import load_workspace


def _write_workspace(root: Path) -> Path:
    """Write a minimal workspace with a manifest and return its folder."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n',
        encoding="utf-8")
    return root


@contextlib.contextmanager
def _serving(tmp_path: Path, **handlers):
    """Serve a minimal workspace over loopback and stop the server after."""
    server = create_server(load_workspace(_write_workspace(tmp_path / "open")),
                           port=0, **handlers)
    thread = serve_in_thread(server)
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _poll(client: AturbClient, job_id: str, status: str) -> dict:
    """Poll one job until it reaches the status and return its snapshot."""
    deadline = time.monotonic() + 10.0
    snapshot: dict = {}
    while time.monotonic() < deadline:
        snapshot = client.get_job(job_id, after=0, include_prompts=False)
        if snapshot["status"] == status:
            return snapshot
        time.sleep(0.05)
    raise AssertionError(f"job did not reach {status}: {snapshot}")


def test_start_poll_and_list_jobs(tmp_path):
    """A started generate job succeeds, swaps the workspace and is listed."""
    fresh = load_workspace(_write_workspace(tmp_path / "fresh"))

    def generate_handler(requirement: str):
        assert requirement == "plate"
        return fresh, {"workspace": "fresh", "status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        client = AturbClient(server.bound_port)
        snapshot = client.start_job("generate", {"requirement": "plate"})
        assert snapshot["status"] in {"queued", "running"}
        job_id = snapshot["job_id"]
        final = _poll(client, job_id, "succeeded")
        assert final["result"] == {"workspace": "fresh", "status": "ok"}
        assert server.workspace.root == fresh.root
        listing = client.list_jobs()
        assert listing["active"] is None
        assert job_id in [job["job_id"] for job in listing["jobs"]]


def test_cancel_job_stops_a_cooperative_job(tmp_path):
    """A cancel stops a cooperative job and the snapshot names the reason."""
    entered = threading.Event()
    fresh = load_workspace(_write_workspace(tmp_path / "fresh"))

    def generate_handler(requirement: str):
        entered.set()
        for _ in range(2000):
            check_cancelled()
            time.sleep(0.01)
        return fresh, {"status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        client = AturbClient(server.bound_port)
        job_id = client.start_job(
            "generate", {"requirement": "plate"})["job_id"]
        assert entered.wait(5.0)
        answer = client.cancel_job(job_id, "stop panel test")
        assert answer["cancel_requested"] is True
        final = _poll(client, job_id, "cancelled")
        assert "stop panel test" in final["error"]


def test_second_job_while_one_is_running_is_refused_with_409(tmp_path):
    """A second start while the slot is busy raises AturbApiError 409."""
    gate = threading.Event()
    entered = threading.Event()

    def generate_handler(requirement: str):
        entered.set()
        gate.wait(10.0)
        return None, {"status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        client = AturbClient(server.bound_port)
        first = client.start_job("generate", {"requirement": "First"})
        assert entered.wait(5.0)
        with pytest.raises(AturbApiError) as exc:
            client.start_job("generate", {"requirement": "Second"})
        assert exc.value.status == 409
        gate.set()
        _poll(client, first["job_id"], "succeeded")


def test_job_argument_validation_refuses_before_any_http_call():
    """Bad job ids and kinds raise ValueError before any request is made."""
    # Any HTTP attempt would answer AturbApiError, not the expected ValueError.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    client = AturbClient(port)
    with pytest.raises(ValueError):
        client.get_job("../bad")
    with pytest.raises(ValueError):
        client.get_job("a/b")
    with pytest.raises(ValueError):
        client.cancel_job("")
    with pytest.raises(ValueError):
        client.start_job("")


def _surface(name: str, **attrs):
    """Return a duck-typed geometry object of the given class name."""
    return type(name, (), attrs)()


class _Vector:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.x, self.y, self.z = x, y, z


class _Face:
    def __init__(self, surface, center_of_mass=None, area=None,
                 bound_box=None) -> None:
        self.ShapeType = "Face"
        self.Surface = surface
        if center_of_mass is not None:
            self.CenterOfMass = center_of_mass
        if area is not None:
            self.Area = area
        if bound_box is not None:
            self.BoundBox = bound_box


class _Edge:
    def __init__(self, curve, length=None, center_of_mass=None, vertexes=()) -> None:
        self.ShapeType = "Edge"
        self.Curve = curve
        if length is not None:
            self.Length = length
        if center_of_mass is not None:
            self.CenterOfMass = center_of_mass
        self.Vertexes = vertexes


class _Vertex:
    def __init__(self, point: _Vector) -> None:
        self.ShapeType = "Vertex"
        self.Point = point


class _SelectionEntry:
    def __init__(self, sub_objects, element_names=(), object_name="", name="") -> None:
        self.SubElementNames = list(element_names)
        self.ObjectName = object_name
        self.Name = name
        self.SubObjects = list(sub_objects)


def _planar_face() -> _Face:
    return _Face(_surface("Plane", Axis=_Vector(0, 0, 1)),
                 center_of_mass=_Vector(10, 10, 0), area=3600.0)


def _cylindrical_face() -> _Face:
    return _Face(_surface("Cylinder", Radius=6.0, Axis=_Vector(0, 0, 1),
                          Center=_Vector(5, 5, 0)),
                 center_of_mass=_Vector(5, 5, 3), area=226.195)


def _circular_edge() -> _Edge:
    return _Edge(_surface("Circle", Radius=4.0, Center=_Vector(0, 0, 0),
                          Axis=_Vector(0, 0, 1)))


def _linear_edge() -> _Edge:
    return _Edge(_surface("Line", Direction=_Vector(2, 0, 0)), length=40.0,
                 center_of_mass=_Vector(20, 0, 0))


def test_duck_typed_geometry_produces_measured_descriptors():
    """Faces, edges and a vertex describe themselves with measured values."""
    assert describe_subobject(object()) is None
    planar = describe_subobject(_planar_face())
    assert planar is not None
    assert planar.kind == "planar_face"
    assert planar.metrics["normal"] == (0.0, 0.0, 1.0)
    assert planar.metrics["center"] == (10.0, 10.0, 0.0)
    assert planar.metrics["area_mm2"] == 3600.0
    assert planar.summary == ("planar face, normal=(0.0, 0.0, 1.0), "
                              "center=(10.0, 10.0, 0.0), area_mm2=3600.0")
    cylindrical = describe_subobject(_cylindrical_face())
    assert cylindrical is not None
    assert cylindrical.kind == "cylindrical_face"
    assert cylindrical.metrics["diameter_mm"] == 12.0
    assert cylindrical.metrics["axis"] == (0.0, 0.0, 1.0)
    assert cylindrical.metrics["center"] == (5.0, 5.0, 0.0)
    assert "diameter_mm=12.0" in cylindrical.summary
    circular = describe_subobject(_circular_edge())
    assert circular is not None
    assert circular.kind == "circular_edge"
    assert circular.metrics["diameter_mm"] == 8.0
    assert circular.metrics["center"] == (0.0, 0.0, 0.0)
    assert circular.metrics["axis"] == (0.0, 0.0, 1.0)
    linear = describe_subobject(_linear_edge())
    assert linear is not None
    assert linear.kind == "linear_edge"
    assert linear.metrics["length_mm"] == 40.0
    assert linear.metrics["midpoint"] == (20.0, 0.0, 0.0)
    assert linear.metrics["direction"] == (1.0, 0.0, 0.0)
    vertex = describe_subobject(_Vertex(_Vector(1, 2, 3)))
    assert vertex is not None
    assert vertex.kind == "vertex"
    assert vertex.metrics["position"] == (1.0, 2.0, 3.0)
    assert vertex.summary == "vertex, position=(1.0, 2.0, 3.0)"


def test_descriptor_fallbacks_use_measured_geometry_only():
    """Missing attributes fall back to other measured geometry."""
    face = _Face(_surface("Plane", Axis=_Vector(0, 1, 0)), area=2.0,
                 bound_box=_surface("BoundBox", Center=_Vector(4.0, 5.0, 6.0)))
    described = describe_subobject(face)
    assert described is not None
    assert described.metrics["center"] == (4.0, 5.0, 6.0)
    edge = _Edge(_surface("Line", Direction=_Vector(0, 0, 0)), length=10.0,
                 vertexes=[_Vertex(_Vector(0, 0, 0)),
                           _Vertex(_Vector(0, 0, 8.0))])
    described = describe_subobject(edge)
    assert described is not None
    assert described.metrics["midpoint"] == (0.0, 0.0, 4.0)
    assert described.metrics["direction"] == (0.0, 0.0, 1.0)


def test_topological_names_never_reach_the_context():
    """Names of the selection entry never appear in the formatted context."""
    entry = _SelectionEntry(
        [_planar_face(), _circular_edge(), _Vertex(_Vector(1, 2, 3))],
        element_names=["Face12", "Edge7", "Vertex3"],
        object_name="Body001_Pocket", name="Pad004")
    features = collect_selection_descriptors([entry])
    assert len(features) == 3
    context = format_selection_context(features)
    for forbidden in ("Face12", "Edge7", "Vertex3", "Body001", "Pad004"):
        assert forbidden not in context


def test_deduplication_preserves_order_and_attach_appends_the_block():
    """Duplicate summaries are dropped in order; attach appends the block."""
    entry = _SelectionEntry([_planar_face(), _planar_face(), _circular_edge()])
    features = collect_selection_descriptors([entry])
    assert [feature.kind for feature in features] == ["planar_face",
                                                      "circular_edge"]
    assert format_selection_context(()) == ""
    assert attach_selection_context(
        "  make it deeper  ", ()) == "make it deeper"
    text = attach_selection_context("  make it deeper  ", features)
    assert text.startswith("make it deeper\n\n")
    assert "Selected geometry context (measured descriptors):" in text
    assert text.endswith(f"- {features[-1].summary}")


def test_capture_active_selection_is_safe_outside_freecad():
    """Without FreeCADGui the live capture returns no descriptor."""
    assert capture_active_selection() == ()
