"""Offline-testable drawing image preparation and bounded dual-read runner."""

from __future__ import annotations

import importlib.util
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path

from aturb.agent.run import compute_cost_usd, estimate_request_tokens
from aturb.agent.spec import DrawingSpec, SpecUnknown, save_spec
from aturb.agent.spec_check import SpecIssue, check_spec_consistency, reconcile_specs
from aturb.agent.spec_prompt import (
    SpecParseError,
    compose_drawing_read_prompt,
    parse_drawing_read_reply,
    spec_prompt_version,
)
from aturb.agent.trace import TraceRecorder
from aturb.agent.types import ImageInput, ModelRequest

DEFAULT_IMAGE_CAP = 5  # starting default; fallback when no module declares a cap
TILE_OVERLAP_RATIO = 0.05  # starting default
PDF_RENDER_SCALE = 2.0  # starting default


@dataclass(frozen=True)
class DrawingReadResult:
    status: str
    spec: DrawingSpec | None
    issues: tuple[SpecIssue, ...]
    spec_toml_path: Path
    spec_md_path: Path
    input_tokens: int
    output_tokens: int
    cost_usd: float
    error: str = ""


def _image_cap() -> int:
    from aturb.agent import images, model
    return min(int(getattr(module, "MAX_IMAGES_PER_REQUEST", DEFAULT_IMAGE_CAP))
               for module in (images, model))


def _pdf_image(path: Path):
    if importlib.util.find_spec("pypdfium2") is None:
        raise ValueError("PDF drawing rasterization requires pypdfium2; convert the sheet to "
                         "PNG/JPEG or install pypdfium2.")
    module = importlib.import_module("pypdfium2")
    document = module.PdfDocument(str(path))
    bitmap = None
    try:
        bitmap = document[0].render(scale=PDF_RENDER_SCALE)
        return bitmap.to_pil().convert("RGB")
    finally:
        if bitmap is not None:
            bitmap.close()
        document.close()


def prepare_drawing_images(
        drawing_path: Path, *, tile_threshold_px: int = 2000) -> tuple[ImageInput, ...]:
    """Return one overview, or four overlapping quadrants plus an overview.

    With a four-image cap the overview is omitted. Caps below four cannot cover
    a large sheet with quadrants and are refused; no call ever exceeds the cap.
    """
    if tile_threshold_px < 1:
        raise ValueError("tile_threshold_px must be positive")
    path = Path(drawing_path)
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".pdf"}:
        raise ValueError("drawing must be a PNG, JPEG, or PDF file")
    from PIL import Image

    from aturb.agent.images import prepare_image
    cap = _image_cap()
    if cap < 1:
        raise ValueError("the per-request image cap must be positive")
    with tempfile.TemporaryDirectory(prefix="aturb_drawing_") as temporary:
        temp = Path(temporary)
        if path.suffix.lower() == ".pdf":
            image = _pdf_image(path)
            source = temp / "page1.png"
            image.save(source, format="PNG")
        else:
            source = path
            with Image.open(path) as opened:
                image = opened.convert("RGB")
        if max(image.size) <= tile_threshold_px:
            return (prepare_image(source, label="overview"),)
        if cap < 4:
            raise ValueError(
                "a tiled drawing requires a per-request image cap of at least 4")
        width, height = image.size
        middle_x, middle_y = width // 2, height // 2
        overlap = max(1, round(min(width, height) * TILE_OVERLAP_RATIO))
        right, bottom = min(
            width, middle_x + overlap), min(height, middle_y + overlap)
        left, top = max(0, middle_x - overlap), max(0, middle_y - overlap)
        boxes = (("tile_tl", (0, 0, right, bottom)), ("tile_tr", (left, 0, width, bottom)),
                 ("tile_bl", (0, top, right, height)), ("tile_br", (left, top, width, height)))
        tiles = []
        for label, box in boxes:
            target = temp / f"{label}.png"
            image.crop(box).save(target, format="PNG")
            tiles.append(prepare_image(target, label=label))
        if cap == 4:
            return tuple(tiles)
        return (prepare_image(source, label="overview"), *tiles)


def _record_request(trace, request, images, estimated, pass_index, attempt) -> None:
    if trace is not None:
        metadata = [{"media_type": image.media_type, "bytes": len(image.data),
                     "label": image.label} for image in images]
        trace.record("spec", "llm_request", "LLM reader call", "running", payload={
            "role": "reader", "pass": pass_index, "attempt": attempt,
            "model": request.model, "prompt_chars": len(request.prompt),
            "image_count": len(images), "images_meta": metadata,
            "estimated_input_tokens": estimated})


def _call(client, request, settings, images, trace, estimated, pass_index, attempt):
    _record_request(trace, request, images, estimated, pass_index, attempt)
    started = time.perf_counter()
    try:
        response = client.complete(request)
    except Exception as exc:
        if trace is not None:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            is_timeout = isinstance(
                exc, TimeoutError) or "timed out" in str(exc).lower()
            kind = "timeout" if is_timeout else "llm_response"
            title = "LLM reader call timed out" if is_timeout else "LLM reader call"
            trace.record("spec", kind, title, "error", duration_ms=elapsed_ms,
                         payload={"error_summary": str(exc), "response_chars": 0})
        raise
    cost = compute_cost_usd(
        response.input_tokens, response.output_tokens,
        float(settings.get("input_price_per_mtok", 0.0)),
        float(settings.get("output_price_per_mtok", 0.0)))
    if trace is not None:
        reasoning_chars = int(getattr(response, "reasoning_chars", 0) or 0)
        trace.record("spec", "llm_response", "LLM reader call", "ok",
                     duration_ms=int((time.perf_counter() - started) * 1000), payload={
                         "input_tokens": response.input_tokens,
                         "output_tokens": response.output_tokens, "cost_usd": cost,
                         "response_chars": len(response.text),
                         "content_chars": len(response.text),
                         "reasoning_chars": reasoning_chars})
    return response, cost


def _result(status, out_dir, spec, issues, totals, trace, error="") -> DrawingReadResult:
    if trace is not None:
        trace.record("spec", "spec_read_done", "Drawing read done", status, payload={
            "dimensions": len(spec.dimensions) if spec else 0,
            "unknowns": len(spec.unresolved_unknowns) if spec else 0, "error": error})
    return DrawingReadResult(status, spec, tuple(issues), out_dir / "spec.toml",
                             out_dir / "spec.md", totals[0], totals[1], totals[2], error)


def read_drawing(
        drawing_path: Path, out_dir: Path, *, client, settings: dict, passes: int = 2,
        trace: TraceRecorder | None = None) -> DrawingReadResult:
    """Read once or twice, reconcile conflicts, and always save a pending spec."""
    if passes not in (1, 2):
        raise ValueError("passes must be 1 or 2")
    out_dir = Path(out_dir)
    totals = [0, 0, 0.0]
    try:
        images = prepare_drawing_images(drawing_path)
    except (OSError, ValueError) as exc:
        return _result("error", out_dir, None, (), totals, trace, str(exc))
    labels = tuple(image.label for image in images)
    reads: list[DrawingSpec] = []
    for pass_index in range(1, passes + 1):
        feedback = ""
        for attempt in range(1, 3):
            prompt = compose_drawing_read_prompt(
                tile_labels=labels, feedback=feedback)
            request = ModelRequest(prompt, str(settings.get("model", "")),
                                   int(settings.get("max_output_tokens", 8000)), images)
            estimated = estimate_request_tokens(
                request, int(settings.get("image_token_estimate", 1500)))
            maximum = int(settings.get("max_input_tokens", 20000))
            if estimated > maximum:
                error = f"the prompt is over the input token cap: {estimated} tokens > {maximum}"
                return _result("error", out_dir, None, (), totals, trace, error)
            try:
                response, cost = _call(client, request, settings, images, trace,
                                       estimated, pass_index, attempt)
            except Exception as exc:
                return _result("error", out_dir, None, (), totals, trace,
                               f"the model call failed: {exc}")
            totals[0] += response.input_tokens
            totals[1] += response.output_tokens
            totals[2] += cost
            try:
                reads.append(parse_drawing_read_reply(
                    response.text, source_file=Path(drawing_path).name,
                    prompt_version=spec_prompt_version()))
                break
            except SpecParseError as exc:
                if attempt == 1:
                    feedback = str(exc)
                    continue
                return _result("error", out_dir, None, (), totals, trace, str(exc))
    spec = reads[0] if passes == 1 else reconcile_specs(reads[0], reads[1])
    issues = check_spec_consistency(spec)
    if (spec.notes.projection_angle == "unknown" and not any(
            item.field == "projection_angle" for item in spec.unresolved_unknowns)):
        identifier = "u_projection" if "u_projection" not in {
            item.id for item in spec.unknowns} else "u_projection_2"
        spec = replace(spec, unknowns=(*spec.unknowns, SpecUnknown(
            identifier, "projection_angle",
            "Is the drawing in first-angle or third-angle projection?")))
    spec = replace(spec, status="pending")
    save_spec(spec, out_dir)
    return _result("ok", out_dir, spec, issues, totals, trace)
