"""Visual critic: a vision model call that reads a contact sheet.

The critic is advisory. It never edits geometry and it never decides whether
a part is accepted; it reports clear geometric discrepancies against the
stated requirement. Renders are evidence, never a verdict.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aturb.agent.critic_prompt import (
    CriticFinding,
    CriticParseError,
    compose_critic_prompt,
    critic_prompt_version,
    parse_critic_reply,
)
from aturb.agent.images import prepare_image
from aturb.agent.run import compute_cost_usd, estimate_request_tokens
from aturb.agent.trace import TraceRecorder
from aturb.agent.types import ModelClient, ModelRequest

__all__ = [
    "CriticFinding",
    "CriticParseError",
    "CriticResult",
    "compose_critic_prompt",
    "critic_prompt_version",
    "critique_renders",
    "parse_critic_reply",
]


@dataclass(frozen=True)
class CriticResult:
    """The outcome of one critic call."""

    status: str
    findings: tuple[CriticFinding, ...]
    summary: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    prompt_version: str
    raw_reply: str
    error: str = ""

    def __post_init__(self) -> None:
        if self.status not in ("ok", "error"):
            raise ValueError(
                f"status must be 'ok' or 'error', got {self.status!r}")

    @property
    def has_high_severity(self) -> bool:
        return any(f.severity == "high" for f in self.findings)

    @property
    def high_severity_findings(self) -> tuple[CriticFinding, ...]:
        return tuple(f for f in self.findings if f.severity == "high")

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "findings": [f.to_dict() for f in self.findings],
            "summary": self.summary,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "prompt_version": self.prompt_version,
            "raw_reply": self.raw_reply,
            "error": self.error,
        }


def _images_meta(images) -> list[dict]:
    return [{"media_type": image.media_type, "bytes": len(image.data),
             "label": image.label} for image in images]


def _record_request(trace, request, images, estimated) -> None:
    if trace is None:
        return
    trace.record("critic", "llm_request", "LLM critic call", "running",
                 payload={"role": "critic", "model": request.model,
                          "prompt_chars": len(request.prompt),
                          "image_count": len(images),
                          "images_meta": _images_meta(images),
                          "estimated_input_tokens": estimated})


def _record_response(trace, response, cost, duration_ms) -> None:
    if trace is None:
        return
    trace.record("critic", "llm_response", "LLM critic call", "ok",
                 duration_ms=duration_ms,
                 payload={"input_tokens": response.input_tokens,
                          "output_tokens": response.output_tokens,
                          "cost_usd": cost,
                          "response_preview": response.text[:2000],
                          "response_chars": len(response.text)})


def _record_done(trace, status, findings, error="") -> None:
    if trace is None:
        return
    trace.record("critic", "critic_done", "Critic done", status,
                 payload={"findings": len(findings),
                          "high_severity": sum(1 for f in findings
                                               if f.severity == "high"),
                          "error": error})


def _call(client, request, trace, settings, images, estimated):
    import time
    _record_request(trace, request, images, estimated)
    started = time.perf_counter()
    response = client.complete(request)
    duration_ms = int((time.perf_counter() - started) * 1000)
    input_price = float(settings.get("input_price_per_mtok", 0.0))
    output_price = float(settings.get("output_price_per_mtok", 0.0))
    cost = compute_cost_usd(response.input_tokens, response.output_tokens,
                            input_price, output_price)
    _record_response(trace, response, cost, duration_ms)
    return response, cost


def critique_renders(
    requirement: str,
    sheet_path: Path | None = None,
    *,
    view_paths: dict[str, Path] | None = None,
    step_title: str = "",
    step_description: str = "",
    measured_summary: str = "",
    client: ModelClient,
    settings: dict,
    trace: TraceRecorder | None = None,
) -> CriticResult:
    """Critique the renders of one part against its requirement.

    Either ``sheet_path`` (a 2x2 contact sheet) or ``view_paths`` (a mapping of
    view name to PNG path) must be given. The call is refused with
    ``status="error"`` when the estimated input tokens exceed the configured
    cap. On a parse failure the call is retried once with parse-error feedback.
    """
    if sheet_path is None and not view_paths:
        raise ValueError("either sheet_path or view_paths must be provided")
    images = []
    if view_paths:
        for name, path in view_paths.items():
            images.append(prepare_image(Path(path), label=str(name)))
    else:
        images.append(prepare_image(Path(sheet_path), label="contact_sheet"))

    prompt = compose_critic_prompt(requirement, step_title, step_description,
                                   measured_summary)
    version = critic_prompt_version()
    model = str(settings.get("model", ""))
    max_output = int(settings.get("max_output_tokens", 8000))
    max_input = int(settings.get("max_input_tokens", 20000))
    image_token_estimate = int(settings.get("image_token_estimate", 1500))
    request = ModelRequest(prompt=prompt, model=model,
                           max_output_tokens=max_output, images=tuple(images))
    estimated = estimate_request_tokens(request, image_token_estimate)
    if estimated > max_input:
        error = (f"the prompt is over the input token cap: "
                 f"{estimated} tokens > {max_input}")
        _record_done(trace, "error", (), error)
        return CriticResult(status="error", findings=(), summary="",
                            input_tokens=0, output_tokens=0, cost_usd=0.0,
                            prompt_version=version, raw_reply="", error=error)

    try:
        response, cost = _call(client, request, trace,
                               settings, images, estimated)
    except Exception as exc:
        error = f"the model call failed: {exc}"
        _record_done(trace, "error", (), error)
        return CriticResult(status="error", findings=(), summary="",
                            input_tokens=0, output_tokens=0, cost_usd=0.0,
                            prompt_version=version, raw_reply="", error=error)

    try:
        findings, summary = parse_critic_reply(response.text)
    except CriticParseError as first_error:
        retry_prompt = (f"{prompt}\n\nYour previous reply could not be parsed: "
                        f"{first_error}. Reply again in the exact format.")
        retry = ModelRequest(prompt=retry_prompt, model=model,
                             max_output_tokens=max_output, images=tuple(images))
        retry_estimated = estimate_request_tokens(retry, image_token_estimate)
        if retry_estimated > max_input:
            error = (f"the retry prompt is over the input token cap: "
                     f"{retry_estimated} tokens > {max_input}")
            _record_done(trace, "error", (), error)
            return CriticResult(status="error", findings=(), summary="",
                                input_tokens=response.input_tokens,
                                output_tokens=response.output_tokens,
                                cost_usd=cost, prompt_version=version,
                                raw_reply=response.text, error=error)
        try:
            response, cost = _call(client, retry, trace, settings, images,
                                   retry_estimated)
            findings, summary = parse_critic_reply(response.text)
        except CriticParseError as second_error:
            error = f"the critic reply could not be parsed: {second_error}"
            _record_done(trace, "error", (), error)
            return CriticResult(status="error", findings=(), summary="",
                                input_tokens=response.input_tokens,
                                output_tokens=response.output_tokens,
                                cost_usd=cost, prompt_version=version,
                                raw_reply=response.text, error=error)
        except Exception as exc:
            error = f"the model call failed: {exc}"
            _record_done(trace, "error", (), error)
            return CriticResult(status="error", findings=(), summary="",
                                input_tokens=0, output_tokens=0, cost_usd=0.0,
                                prompt_version=version, raw_reply="", error=error)

    _record_done(trace, "ok", findings)
    return CriticResult(status="ok", findings=findings, summary=summary,
                        input_tokens=response.input_tokens,
                        output_tokens=response.output_tokens,
                        cost_usd=cost, prompt_version=version,
                        raw_reply=response.text)
