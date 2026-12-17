"""Offline parser, image tiling, dual-read runner, and spec CLI tests."""

from __future__ import annotations

import subprocess
import sys

import pytest
from PIL import Image

from aturb.agent import images as image_module
from aturb.agent import model as model_module
from aturb.agent.spec import load_spec
from aturb.agent.spec_prompt import SpecParseError, parse_drawing_read_reply
from aturb.agent.spec_read import prepare_drawing_images, read_drawing
from aturb.agent.trace import TraceRecorder
from aturb.agent.types import ModelResponse
from aturb.cli import main


def _reply(value=70, projection="third"):
    return f"""SUMMARY: Rectangular mounting plate
NOTES:
material: MS
thickness_mm: 2
units: mm
projection_angle: {projection}
scale: 1:1
hole_count: 2
hole_diameters_mm: 5, 10
DIMENSION:
id: overall_length
feature: overall length
value: {value}
unit: mm
tolerance: +/-0.1
view: front
confidence: high
"""


def _png(path, size=(80, 60)):
    Image.new("RGB", size, (220, 220, 220)).save(path, format="PNG")
    return path


def _settings(**overrides):
    values = {"model": "fake-vision", "max_input_tokens": 20000,
              "max_output_tokens": 4000, "image_token_estimate": 1500,
              "input_price_per_mtok": 1.0, "output_price_per_mtok": 2.0}
    values.update(overrides)
    return values


class _Client:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.replies) - 1)
        return ModelResponse(self.replies[index], 100, 50)


def test_parse_full_and_markdown_wrapped_reply():
    text = _reply() + "CHAIN: overall_length = left + right\nUNKNOWN: material | Which alloy?\n"
    spec = parse_drawing_read_reply(
        "```text\n" + text + "```\n", source_file="sheet.png")
    assert spec.summary == "Rectangular mounting plate"
    assert spec.notes.hole_diameters_mm == (5, 10)
    assert spec.dimensions[0].value == 70
    assert spec.chains[0].part_ids == ("left", "right")
    assert spec.unknowns[0].field == "material"


def test_parse_malformed_reply_lists_errors():
    with pytest.raises(SpecParseError) as caught:
        parse_drawing_read_reply(
            "NOTES:\nprojection_angle: second\nDIMENSION:\nid: d\nvalue: nope\n")
    message = str(caught.value)
    assert "SUMMARY" in message and "missing" in message and "projection_angle" in message


def test_import_does_not_eagerly_import_pillow():
    subprocess.run([sys.executable, "-c",
                    "import sys; import aturb.agent.spec_read; assert 'PIL' not in sys.modules"],
                   check=True, capture_output=True, text=True)


def test_standard_and_oversized_png_respect_real_image_cap(tmp_path):
    assert len(prepare_drawing_images(_png(tmp_path / "small.png"))) == 1
    large = prepare_drawing_images(_png(tmp_path / "large.png", (2400, 1800)))
    declared = [getattr(module, "MAX_IMAGES_PER_REQUEST", None)
                for module in (image_module, model_module)]
    declared = [value for value in declared if value is not None]
    cap = min(declared) if declared else 5
    assert len(large) <= cap
    assert len(large) == (5 if cap >= 5 else 4)
    assert [image.label for image in large[-4:]
            ] == ["tile_tl", "tile_tr", "tile_bl", "tile_br"]


def test_four_image_cap_omits_overview(tmp_path, monkeypatch):
    monkeypatch.setattr(
        image_module, "MAX_IMAGES_PER_REQUEST", 4, raising=False)
    prepared = prepare_drawing_images(
        _png(tmp_path / "large.png", (2400, 1800)))
    assert len(prepared) == 4
    assert all(image.label.startswith("tile_") for image in prepared)


def test_pdf_without_optional_rasterizer_is_actionable(tmp_path, monkeypatch):
    path = tmp_path / "sheet.pdf"
    path.write_bytes(b"%PDF-offline")
    monkeypatch.setattr(
        "aturb.agent.spec_read.importlib.util.find_spec", lambda name: None)
    with pytest.raises(ValueError, match="requires pypdfium2"):
        prepare_drawing_images(path)


def test_dual_read_reconciles_and_trace_has_no_image_payload(tmp_path):
    drawing = _png(tmp_path / "sheet.png")
    client = _Client([_reply(70), _reply(75)])
    result = read_drawing(drawing, tmp_path / "out", client=client,
                          settings=_settings(), trace=TraceRecorder(tmp_path / "out"))
    assert result.status == "ok" and result.spec is not None
    assert "dim:overall_length" in {
        item.field for item in result.spec.unresolved_unknowns}
    assert result.spec_toml_path.is_file() and result.spec_md_path.is_file()
    trace = (tmp_path / "out" / "trace.jsonl").read_text(encoding="utf-8")
    assert '"role":"reader"' in trace and "spec_read_done" in trace
    assert "base64" not in trace and "data:image" not in trace


def test_read_retries_once_on_parse_error(tmp_path):
    client = _Client(["not a drawing reply", _reply()])
    result = read_drawing(_png(tmp_path / "sheet.png"), tmp_path / "out",
                          client=client, settings=_settings(), passes=1)
    assert result.status == "ok"
    assert len(client.requests) == 2
    assert "previous reply could not be parsed" in client.requests[1].prompt


def test_read_refuses_over_token_budget(tmp_path):
    client = _Client([_reply()])
    result = read_drawing(_png(tmp_path / "sheet.png"), tmp_path / "out", client=client,
                          settings=_settings(max_input_tokens=10), passes=1)
    assert result.status == "error" and "input token cap" in result.error
    assert not client.requests


def _config(path):
    path.write_text("""[agent]
model = "fake"
[agent.vision]
provider = "fake"
model = "fake-vision"
base_url = "http://offline.invalid"
stream = false
""", encoding="utf-8")
    return path


def test_spec_cli_read_show_confirm_and_check(tmp_path, monkeypatch, capsys):
    drawing = _png(tmp_path / "sheet.png")
    out = tmp_path / "out"
    client = _Client([_reply(projection="unknown")])
    monkeypatch.setattr(
        "aturb.agent.model.vision_client_from_config", lambda cfg: client)
    config = _config(tmp_path / "config.toml")
    assert main(["spec", "read", str(drawing), "--out", str(out),
                 "--config", str(config), "--passes", "1"]) == 0
    assert main(["spec", "show", str(out)]) == 0
    assert "PENDING CONFIRMATION" in capsys.readouterr().out
    assert main(["spec", "confirm", str(out)]) == 1
    assert main(["spec", "confirm", str(out), "--set",
                "projection_angle=third"]) == 0
    assert load_spec(out).status == "confirmed"
    (out / "result.toml").write_text(
        "is_single_solid = true\nbbox_size = [70.0, 40.0, 2.0]\n"
        "hole_count = 2\nholes = [{ diameter = 5.0 }, { diameter = 10.0 }]\n",
        encoding="utf-8")
    assert main(["spec", "check", str(out)]) == 0
    output = capsys.readouterr().out
    assert "PASS single_solid" in output and "PASS envelope_bbox_x" in output
