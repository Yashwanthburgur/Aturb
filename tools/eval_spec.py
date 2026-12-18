"""Evaluate the drawing reader on the Phase 23 synthetic benchmark.

Renders every case PNG, runs ``read_drawing`` (or deterministic canned replies
with ``--dry-run``), scores the key extraction checks per case, isolates
per-case errors without aborting, and writes a JSON and a Markdown report. No
live API call is made with ``--dry-run``.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from aturb.agent.spec_read import read_drawing
from aturb.agent.types import ModelResponse
from aturb.config import load_config
from tools.spec_cases import CASES, SpecCase, build_case

DIM_TOLERANCE = 0.05  # starting default: relative tolerance on extracted values


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    status: str
    dims_extracted: int
    projection: str
    units: str
    unknowns: int
    issues: int
    checks: dict
    passed: bool
    error: str
    elapsed_seconds: float = 0.0


def _safe_text(text: object, limit: int = 400) -> str:
    """Redact credentials/image payloads and return a one-line excerpt."""
    value = re.sub(
        r"(?i)\b(?:bearer\s+|(?:api[_-]?key|authorization|access_token)"
        r"\s*[:=]\s*)[^\s,;]+", "[redacted]", str(text or ""))
    value = re.sub(r"data:image/[^;]+;base64,\S+", "[image omitted]", value)
    return " ".join(value.split())[:limit]


def _selected_cases(values: list[str] | None) -> tuple[SpecCase, ...]:
    requested = [item.strip() for value in values or []
                 for item in value.split(",") if item.strip()]
    if not requested:
        return CASES
    by_id = {case.case_id: case for case in CASES}
    unknown = [case_id for case_id in requested if case_id not in by_id]
    if unknown:
        raise ValueError(f"unknown case id(s): {', '.join(unknown)}")
    return tuple(by_id[case_id] for case_id in requested)


def _canned_reply(case: SpecCase) -> str:
    lines = [f"SUMMARY: {case.summary}", "NOTES:",
             f"material: {case.material}"]
    if case.thickness_mm is not None:
        lines.append(f"thickness_mm: {case.thickness_mm:g}")
    lines += [f"units: {case.units}",
              f"projection_angle: {case.projection}",
              f"scale: {case.scale}"]
    if case.hole_count is not None:
        lines.append(f"hole_count: {case.hole_count}")
    lines.append("hole_diameters_mm: "
                 + (", ".join(f"{d:g}" for d in case.hole_diameters_mm) or "none"))
    for dim_id, feature, value in case.dimensions:
        lines += ["DIMENSION:", f"id: {dim_id}", f"feature: {feature}",
                  f"value: {value:g}", f"unit: {case.units}", "tolerance: ",
                  "view: front", "confidence: high"]
    if case.chain is not None:
        total, parts = case.chain
        lines.append(f"CHAIN: {total} = " + " + ".join(parts))
    if case.projection == "unknown":
        lines.append("UNKNOWN: projection_angle | "
                     "Is the drawing in first-angle or third-angle projection?")
    return "\n".join(lines) + "\n"


class _FakeClient:
    def __init__(self, text: str):
        self._text = text

    def complete(self, request):
        return ModelResponse(text=self._text, input_tokens=100, output_tokens=50)


def _score(case: SpecCase, result) -> dict:
    spec = result.spec
    checks: dict = {}
    if spec is None:
        return {"completed": False}
    values = [(dim.value, dim.unit) for dim in spec.dimensions]
    dims_ok = all(
        any(abs(v - value) <= DIM_TOLERANCE * max(value, 1.0) and u == case.units
            for v, u in values)
        for _, _, value in case.dimensions)
    checks["dims_ok"] = dims_ok
    checks["units_ok"] = spec.notes.units == case.units
    checks["projection_ok"] = spec.notes.projection_angle == case.projection
    checks["unknown_projection_detected"] = (
        case.projection != "unknown" or any(
            item.field == "projection_angle" for item in spec.unresolved_unknowns))
    checks["completed"] = result.status == "ok"
    return checks


def _run_case(case: SpecCase, out_dir: Path, client, settings: dict,
              passes: int, dry_run: bool) -> CaseResult:
    started = time.perf_counter()
    case_dir = out_dir / case.case_id
    drawing = build_case(case, case_dir)
    if dry_run:
        client = _FakeClient(_canned_reply(case))
    result = read_drawing(drawing, case_dir, client=client,
                          settings=settings, passes=passes)
    checks = _score(case, result)
    spec = result.spec
    return CaseResult(
        case_id=case.case_id, status=result.status,
        dims_extracted=len(spec.dimensions) if spec else 0,
        projection=spec.notes.projection_angle if spec else "-",
        units=spec.notes.units if spec else "-",
        unknowns=len(spec.unresolved_unknowns) if spec else 0,
        issues=len(result.issues), checks=checks,
        passed=all(checks.values()), error=_safe_text(result.error),
        elapsed_seconds=time.perf_counter() - started)


def _progress(index: int, total: int, result: CaseResult) -> str:
    return (f"[{index}/{total}] {result.case_id} -> "
            f"{'ok' if result.passed else 'FAIL'} "
            f"({result.elapsed_seconds:.1f}s, dims={result.dims_extracted}, "
            f"issues={result.issues}, unknowns={result.unknowns})")


def _report(results: list[CaseResult]) -> str:
    lines = ["# Phase 23 drawing-reader evaluation report", "",
             "| case_id | status | dims | projection | units | unknowns | issues | sec | pass |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r.case_id} | {r.status} | {r.dims_extracted} "
                     f"| {r.projection} | {r.units} | {r.unknowns} | {r.issues} "
                     f"| {r.elapsed_seconds:.1f} | {'PASS' if r.passed else 'FAIL'} |")
    passed = sum(1 for r in results if r.passed)
    lines += ["", f"Passed {passed}/{len(results)} cases"]
    for r in results:
        if r.error:
            lines += ["", f"## {r.case_id}", f"Error: {r.error}"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--passes", type=int, default=2, choices=(1, 2))
    parser.add_argument("--case", action="append",
                        default=[], metavar="CASE_ID")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        cases = _selected_cases(args.case)
    except ValueError as exc:
        parser.error(str(exc))
    args.out.mkdir(parents=True, exist_ok=True)

    client = None
    settings = {"model": "vision", "max_input_tokens": 20000,
                "max_output_tokens": 4000, "image_token_estimate": 1500}
    if not args.dry_run:
        from aturb.agent.config import vision_settings
        from aturb.agent.model import vision_client_from_config
        cfg = load_config(args.config)
        settings = vision_settings(cfg)
        client = vision_client_from_config(cfg)

    results = []
    try:
        for index, case in enumerate(cases, start=1):
            try:
                result = _run_case(case, args.out, client, settings,
                                   args.passes, args.dry_run)
            except Exception as exc:
                result = CaseResult(
                    case_id=case.case_id, status="error", dims_extracted=0,
                    projection="-", units="-", unknowns=0, issues=0,
                    checks={"completed": False}, passed=False,
                    error=_safe_text(exc, 500))
            results.append(result)
            print(_progress(index, len(cases), result), flush=True)
        report = _report(results)
        print("Writing spec_eval_results.json and spec_eval_report.md...",
              flush=True)
        (args.out / "spec_eval_report.md").write_text(report, encoding="utf-8")
        payload = {"results": [r.__dict__ for r in results]}
        (args.out / "spec_eval_results.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8")
        print("Done.", flush=True)
        print(report)
        return 0 if all(r.passed for r in results) else 1
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()


if __name__ == "__main__":
    raise SystemExit(main())
