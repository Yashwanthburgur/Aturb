"""Evaluate the visual critic on the planted-error benchmark.

Builds every case's STEP, renders the contact sheet, runs the critic (or
deterministic canned replies with ``--dry-run``), scores the results against
the pre-registered gates and writes a report. No live API call is made with
``--dry-run``.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from aturb.agent.critic import critique_renders
from aturb.agent.types import ModelResponse
from aturb.config import load_config
from aturb.verify.render import contact_sheet, render_views
from tools.critic_cases import CASES, CriticCase, build_case

_SEVERITY_LEVEL = {"low": 1, "medium": 2, "high": 3}


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    kind: str
    planted_severity: str
    status: str
    flagged: bool
    high_severity_flagged: bool
    findings: list[dict]
    error: str
    elapsed_seconds: float = 0.0
    raw_reply: str = ""


def _safe_text(text: object, limit: int = 800) -> str:
    """Redact credentials/image payloads and return a one-line excerpt."""
    value = re.sub(
        r"(?i)\b(?:bearer\s+|(?:api[_-]?key|authorization|access_token)"
        r"\s*[:=]\s*)[^\s,;]+", "[redacted]", str(text or ""))
    value = re.sub(r"data:image/[^;]+;base64,\S+", "[image omitted]", value)
    return " ".join(value.split())[:limit]


def _selected_cases(values: list[str] | None) -> tuple[CriticCase, ...]:
    requested = [item.strip() for value in values or []
                 for item in value.split(",") if item.strip()]
    if not requested:
        return CASES
    by_id = {case.case_id: case for case in CASES}
    unknown = [case_id for case_id in requested if case_id not in by_id]
    if unknown:
        raise ValueError(f"unknown case id(s): {', '.join(unknown)}")
    return tuple(by_id[case_id] for case_id in requested)


def _progress(index: int, total: int, result: CaseResult) -> str:
    verdict = ("ERROR" if result.status == "error"
               else "ISSUES" if result.findings else "PASS")
    counts = [f"{sum(f.get('severity') == level for f in result.findings)} {level}"
              for level in ("high", "medium", "low")
              if any(f.get("severity") == level for f in result.findings)]
    detail = ", ".join(counts) if counts else "0 findings"
    return (f"[{index}/{total}] {result.case_id} -> {verdict} "
            f"({result.elapsed_seconds:.1f}s, {detail})")


class _FakeClient:
    """A fake vision client that answers with a fixed canned reply."""

    def __init__(self, text: str):
        self._text = text

    def complete(self, request):
        return ModelResponse(text=self._text, input_tokens=100, output_tokens=50)


def _canned_reply(case: CriticCase) -> str:
    if case.kind == "clean":
        return "VERDICT: PASS"
    return (
        "VERDICT: ISSUES\n"
        "FINDING:\n"
        f"severity: {case.planted_severity}\n"
        "view: multiple\n"
        "feature: planted error\n"
        f"observation: {case.expected_finding}\n"
        "suggested_fix: correct the geometry to match the requirement\n"
    )


def _run_case(case: CriticCase, out_dir: Path, client, settings: dict,
              dry_run: bool) -> CaseResult:
    started = time.perf_counter()
    case_dir = out_dir / case.case_id
    step_path = build_case(case, case_dir)
    views = render_views(step_path, case_dir / "renders")
    sheet = contact_sheet(views, case_dir / "sheet.png")
    if dry_run:
        client = _FakeClient(_canned_reply(case))
    result = critique_renders(case.requirement, sheet, client=client,
                              settings=settings)
    planted_level = _SEVERITY_LEVEL.get(case.planted_severity, 0)
    flagged = any(_SEVERITY_LEVEL.get(f.severity, 0) >= planted_level
                  for f in result.findings) if case.kind == "planted" else False
    high = any(f.severity == "high" for f in result.findings)
    return CaseResult(
        case_id=case.case_id, kind=case.kind,
        planted_severity=case.planted_severity, status=result.status,
        flagged=flagged, high_severity_flagged=high,
        findings=[f.to_dict() for f in result.findings],
        error=_safe_text(result.error), elapsed_seconds=time.perf_counter() - started,
        raw_reply=_safe_text(result.raw_reply))


def _score(results: list[CaseResult]) -> dict:
    tp = sum(1 for r in results if r.kind == "planted" and r.flagged)
    fn = sum(1 for r in results if r.kind == "planted" and not r.flagged)
    fp = sum(1 for r in results if r.kind ==
             "clean" and r.high_severity_flagged)
    tn = sum(1 for r in results if r.kind ==
             "clean" and not r.high_severity_flagged)
    tp_high = sum(1 for r in results if r.kind ==
                  "planted" and r.high_severity_flagged)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    high_precision = tp_high / (tp_high + fp) if tp_high + fp else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "precision": precision, "recall": recall,
            "high_severity_precision": high_precision,
            "false_positive_rate": fpr}


def _gate(score: dict) -> bool:
    return (score["high_severity_precision"] >= 0.85
            and score["false_positive_rate"] <= 0.15
            and score["recall"] >= 0.75)


def _report(results: list[CaseResult], score: dict, gate: bool) -> str:
    lines = ["# Visual critic evaluation report", "",
             "| case_id | kind | planted | status | flagged | high | findings | seconds |",
             "|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r.case_id} | {r.kind} | {r.planted_severity or '-'} "
                     f"| {r.status} | {r.flagged} | {r.high_severity_flagged} "
                     f"| {len(r.findings)} | {r.elapsed_seconds:.1f} |")
    lines += ["", f"TP={score['tp']} FP={score['fp']} TN={score['tn']} FN={score['fn']}",
              f"precision={score['precision']:.3f} recall={score['recall']:.3f}",
              f"high_severity_precision={score['high_severity_precision']:.3f}",
              f"false_positive_rate={score['false_positive_rate']:.3f}",
              "", f"GATE: {'PASS' if gate else 'FAIL'}"]
    for r in results:
        lines += ["", f"## {r.case_id}"]
        if r.error:
            lines.append(f"Error: {r.error}")
        for finding in r.findings:
            lines.append(
                f"- {finding['severity']} / {finding['view']} / {finding['feature']}: "
                f"{finding['observation']} Fix: {finding['suggested_fix']}")
        lines.append(f"Raw reply: {r.raw_reply or '-'}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--case", action="append", default=[], metavar="CASE_ID",
                        help="run only this case; repeat or use comma-separated ids")
    args = parser.parse_args(argv)
    try:
        cases = _selected_cases(args.case)
    except ValueError as exc:
        parser.error(str(exc))
    args.out.mkdir(parents=True, exist_ok=True)

    client = None
    settings = {"model": "critic", "max_input_tokens": 20000,
                "max_output_tokens": 4000, "image_token_estimate": 1500}
    if not args.dry_run:
        from aturb.agent.config import vision_settings
        from aturb.agent.model import vision_client_from_config
        cfg = load_config(args.config)
        settings = vision_settings(cfg)
        client = vision_client_from_config(cfg)

    results = []
    for index, case in enumerate(cases, start=1):
        started = time.perf_counter()
        try:
            result = _run_case(case, args.out, client, settings, args.dry_run)
        except Exception as exc:
            result = CaseResult(
                case_id=case.case_id, kind=case.kind,
                planted_severity=case.planted_severity, status="error",
                flagged=False, high_severity_flagged=False, findings=[],
                error=_safe_text(exc, 500),
                elapsed_seconds=time.perf_counter() - started)
        results.append(result)
        print(_progress(index, len(cases), result), flush=True)
    score = _score(results)
    gate = _gate(score)
    report = _report(results, score, gate)
    (args.out / "critic_eval_report.md").write_text(report, encoding="utf-8")
    payload = {"score": score, "gate": gate,
               "results": [r.__dict__ for r in results]}
    (args.out / "critic_eval_results.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8")
    print(report)
    return 0 if gate else 1


if __name__ == "__main__":
    raise SystemExit(main())
