"""Clean-control false-positive benchmark for the visual critic (ADR-0025).

Generates 30 deterministic, CAD-neutral clean-control STEP files offline via
build123d, renders contact sheets, runs the visual critic (or canned PASS
replies with ``--dry-run``), and evaluates the ADR-0025 gate
(n >= 30 clean controls, FP rate <= 0.05, zero errors).
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from build123d import Box, Cylinder, Location, export_step, fillet

from aturb.agent.critic import critique_renders
from aturb.agent.types import ModelResponse
from aturb.config import load_config
from aturb.verify.render import contact_sheet, render_views
from tools.critic_cases import CriticCase

FP_RATE_MAX = 0.05  # starting default (ADR-0025)
MIN_CLEAN_CONTROLS = 30  # starting default (ADR-0025)


@dataclass(frozen=True)
class ControlResult:
    case_id: str
    status: str
    high_severity_flagged: bool
    findings: list[dict]
    error: str
    elapsed_seconds: float = 0.0
    raw_reply: str = ""


def _plate(
    x: float, y: float, z: float, holes: tuple[tuple[float, float, float], ...] = (),
):
    part = Box(x, y, z)
    for hx, hy, radius in holes:
        part = part - Cylinder(radius, z + 2).locate(Location((hx, hy, 0)))
    return part


def _plate_filleted():
    part = Box(80, 50, 8)
    edges = [e for e in part.edges()
             if abs(e.center().X) > 39 and abs(e.center().Y) > 24]
    return fillet(edges, 6) if edges else part


def _plate_slot():
    part = Box(100, 50, 6)
    slot = (Box(30, 10, 8)
            + Cylinder(5, 8).locate(Location((-15, 0, 0)))
            + Cylinder(5, 8).locate(Location((15, 0, 0))))
    return part - slot


def _plate_pocket():
    return Box(90, 60, 12) - Box(50, 30, 6).locate(Location((0, 0, 3)))


def _plate_boss(bore: bool = False):
    part = Box(80, 60, 6) + Cylinder(15, 16).locate(Location((0, 0, 9)))
    if bore:
        part = part - Cylinder(6, 26).locate(Location((0, 0, 6)))
    return part


def _l_bracket(base_holes: bool = False, wall_holes: bool = False, rib: bool = False):
    part = Box(60, 40, 4) + Box(4, 40, 28).locate(Location((-28, 0, 12)))
    if rib:
        part = part + Box(20, 4, 20).locate(Location((-18, 0, 10)))
    if base_holes:
        for y in (-10.0, 10.0):
            part = part - Cylinder(3, 8).locate(Location((10, y, 0)))
    if wall_holes:
        for y in (-10.0, 10.0):
            hole = Cylinder(3, 10).moved(Location((-28, y, 15), (0, 90, 0)))
            part = part - hole
    return part


def _u_channel(
    long_sides: bool = False, base_holes: bool = False, flange_holes: bool = False,
):
    part = Box(80, 40, 3)
    if long_sides:
        for y in (-18.5, 18.5):
            part = part + Box(80, 3, 25).locate(Location((0, y, 11)))
    else:
        for x in (-38.5, 38.5):
            part = part + Box(3, 40, 25).locate(Location((x, 0, 11)))
    if base_holes:
        for x in (-20.0, 20.0):
            part = part - Cylinder(3, 8).locate(Location((x, 0, 0)))
    if flange_holes:
        for x in (-38.5, 38.5):
            hole = Cylinder(4, 10).moved(Location((x, 0, 13), (0, 90, 0)))
            part = part - hole
    return part


def _z_bracket():
    return (Box(60, 40, 3)
            + Box(3, 40, 25).locate(Location((28.5, 0, 11)))
            + Box(3, 40, 25).locate(Location((-28.5, 0, -11))))


def _flanged_hub(bolts: bool = False):
    flange = Cylinder(40, 10)
    hub = Cylinder(20, 30).locate(Location((0, 0, 15)))
    bore = Cylinder(10, 50).locate(Location((0, 0, 10)))
    part = flange + hub - bore
    if bolts:
        for x, y in ((30, 0), (-30, 0), (0, 30), (0, -30)):
            part = part - Cylinder(3, 14).locate(Location((x, y, 0)))
    return part


_BUILDERS = {
    "ctrl_01_plate_plain": lambda: _plate(80, 40, 6),
    "ctrl_02_plate_2holes": lambda: _plate(100, 50, 6, ((-30, 0, 4), (30, 0, 4))),
    "ctrl_03_plate_4holes": lambda: _plate(
        80, 40, 6, ((-30, -10, 3), (-30, 10, 3), (30, -10, 3), (30, 10, 3))),
    "ctrl_04_plate_center_bore": lambda: _plate(90, 90, 8, ((0, 0, 15),)),
    "ctrl_05_plate_6holes": lambda: _plate(
        120, 60, 5, tuple((x, y, 3) for x in (-45, 0, 45) for y in (-18, 18))),
    "ctrl_06_plate_filleted": _plate_filleted,
    "ctrl_07_plate_slot": _plate_slot,
    "ctrl_08_plate_pocket": _plate_pocket,
    "ctrl_09_plate_boss": lambda: _plate_boss(False),
    "ctrl_10_plate_boss_bore": lambda: _plate_boss(True),
    "ctrl_11_stepped_plate": lambda: (
        Box(100, 50, 6) + Box(50, 50, 8).locate(Location((-25, 0, 5)))),
    "ctrl_12_notched_plate": lambda: (
        Box(100, 60, 6) - Box(22, 22, 8).locate(Location((40, 20, 0)))),
    "ctrl_13_l_bracket_plain": lambda: _l_bracket(),
    "ctrl_14_l_bracket_base_holes": lambda: _l_bracket(base_holes=True),
    "ctrl_15_l_bracket_wall_holes": lambda: _l_bracket(wall_holes=True),
    "ctrl_16_l_bracket_both_holes": lambda: _l_bracket(base_holes=True, wall_holes=True),
    "ctrl_17_l_bracket_ribbed": lambda: _l_bracket(rib=True),
    "ctrl_18_u_channel_ends": lambda: _u_channel(),
    "ctrl_19_u_channel_long": lambda: _u_channel(long_sides=True),
    "ctrl_20_u_channel_base_holes": lambda: _u_channel(base_holes=True),
    "ctrl_21_u_channel_flange_holes": lambda: _u_channel(flange_holes=True),
    "ctrl_22_z_bracket": _z_bracket,
    "ctrl_23_plain_cylinder": lambda: Cylinder(20, 50),
    "ctrl_24_bushing_sleeve": lambda: Cylinder(25, 40) - Cylinder(12, 44),
    "ctrl_25_stepped_shaft": lambda: (
        Cylinder(15, 40) + Cylinder(10, 35).locate(Location((0, 0, 32.5)))),
    "ctrl_26_flanged_hub_plain": lambda: _flanged_hub(False),
    "ctrl_27_flanged_hub_4bolts": lambda: _flanged_hub(True),
    "ctrl_28_hollow_enclosure": lambda: (
        Box(90, 60, 30) - Box(78, 48, 26).locate(Location((0, 0, 4)))),
    "ctrl_29_t_block": lambda: (
        Box(80, 40, 10) + Box(20, 40, 30).locate(Location((0, 0, 15)))),
    "ctrl_30_c_block": lambda: (
        Box(60, 40, 30) - Box(36, 44, 16).locate(Location((14, 0, 0)))),
}

_SPECS: tuple[tuple[str, str], ...] = (
    ("ctrl_01_plate_plain", "80 x 40 x 6 mm solid rectangular plate with no holes."),
    ("ctrl_02_plate_2holes", "100 x 50 x 6 mm plate with two 8 mm holes 60 mm apart."),
    ("ctrl_03_plate_4holes", "80 x 40 x 6 mm plate with four 6 mm corner through-holes."),
    ("ctrl_04_plate_center_bore",
     "90 x 90 x 8 mm plate with a centered 30 mm through-bore."),
    ("ctrl_05_plate_6holes", "120 x 60 x 5 mm plate with six 6 mm holes in a 3 x 2 grid."),
    ("ctrl_06_plate_filleted", "80 x 50 x 8 mm plate with 6 mm fillets on all 4 corners."),
    ("ctrl_07_plate_slot", "100 x 50 x 6 mm plate with a centered 40 x 10 mm through-slot."),
    ("ctrl_08_plate_pocket",
     "90 x 60 x 12 mm plate with a 50 x 30 mm blind pocket 6 mm deep."),
    ("ctrl_09_plate_boss", "80 x 60 x 6 mm plate with a centered 30 mm boss rising 14 mm."),
    ("ctrl_10_plate_boss_bore", "80 x 60 x 6 mm plate with a 30 mm boss and 12 mm bore."),
    ("ctrl_11_stepped_plate",
     "100 x 50 mm stepped plate, thicker on one half than the other."),
    ("ctrl_12_notched_plate", "100 x 60 x 6 mm plate with a square cutout on one corner."),
    ("ctrl_13_l_bracket_plain",
     "60 x 40 x 4 mm L-bracket with a 24 mm tall vertical wall."),
    ("ctrl_14_l_bracket_base_holes",
     "60 x 40 x 4 mm L-bracket with two 6 mm base holes."),
    ("ctrl_15_l_bracket_wall_holes",
     "60 x 40 x 4 mm L-bracket with two 6 mm wall holes."),
    ("ctrl_16_l_bracket_both_holes",
     "60 x 40 x 4 mm L-bracket with 2 base and 2 wall holes."),
    ("ctrl_17_l_bracket_ribbed",
     "60 x 40 x 4 mm L-bracket with a centered stiffening rib."),
    ("ctrl_18_u_channel_ends",
     "80 x 40 x 3 mm U-channel with upward flanges on 40 mm ends."),
    ("ctrl_19_u_channel_long",
     "80 x 40 x 3 mm U-channel with upward flanges on 80 mm sides."),
    ("ctrl_20_u_channel_base_holes",
     "80 x 40 x 3 mm U-channel with end flanges and 2 holes."),
    ("ctrl_21_u_channel_flange_holes",
     "80 x 40 x 3 mm U-channel with an 8 mm hole per flange."),
    ("ctrl_22_z_bracket", "60 x 40 x 3 mm Z-bracket with one upward and one downward flange."),
    ("ctrl_23_plain_cylinder", "40 mm diameter by 50 mm tall solid cylinder."),
    ("ctrl_24_bushing_sleeve", "50 mm OD, 24 mm bore, 40 mm tall cylindrical bushing."),
    ("ctrl_25_stepped_shaft", "Two-step shaft: 30 mm base and 20 mm upper section."),
    ("ctrl_26_flanged_hub_plain",
     "80 mm flange with a 40 mm hub and a 20 mm through-bore."),
    ("ctrl_27_flanged_hub_4bolts",
     "80 mm flange, 40 mm hub, 20 mm bore, and four 6 mm bolts."),
    ("ctrl_28_hollow_enclosure",
     "90 x 60 x 30 mm open-top enclosure with 6 mm walls and floor."),
    ("ctrl_29_t_block", "80 x 40 x 10 mm base with a centered 20 mm vertical rib (T-block)."),
    ("ctrl_30_c_block", "60 x 40 x 30 mm C-block with an open horizontal side slot."),
)

CLEAN_CONTROLS: tuple[CriticCase, ...] = tuple(
    CriticCase(case_id, "clean", "", requirement, "") for case_id, requirement in _SPECS
)


def build_control_case(case: CriticCase, out_dir: Path) -> Path:
    """Build one clean-control STEP file into ``out_dir`` and return its path."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "part.step"
    export_step(_BUILDERS[case.case_id](), str(path))
    return path


def score_controls(results: list[ControlResult]) -> dict:
    """Score clean-control outcomes against the ADR-0025 false-positive gate."""
    total = len(results)
    errors = sum(1 for r in results if r.status == "error")
    fp = sum(1 for r in results if r.status !=
             "error" and r.high_severity_flagged)
    tn = sum(1 for r in results if r.status !=
             "error" and not r.high_severity_flagged)
    denom = fp + tn
    fpr = fp / denom if denom else 1.0
    fp_gate = errors == 0 and denom > 0 and fpr <= FP_RATE_MAX
    sample_gate = total >= MIN_CLEAN_CONTROLS
    return {
        "total": total, "fp": fp, "tn": tn, "errors": errors,
        "false_positive_rate": fpr, "fp_rate_max": FP_RATE_MAX,
        "min_controls": MIN_CLEAN_CONTROLS,
        "fp_gate": fp_gate, "sample_gate": sample_gate,
        "gate": fp_gate and sample_gate,
    }


def _safe_text(text: object, limit: int = 400) -> str:
    value = re.sub(
        r"(?i)\b(?:bearer\s+|(?:api[_-]?key|authorization|access_token)"
        r"\s*[:=]\s*)[^\s,;]+", "[redacted]", str(text or ""))
    value = re.sub(r"data:image/[^;]+;base64,\S+", "[image omitted]", value)
    return " ".join(value.split())[:limit]


class _DryClient:
    def complete(self, request):
        return ModelResponse(text="VERDICT: PASS", input_tokens=80, output_tokens=10)


def _select_cases(ids: list[str], limit: int | None) -> tuple[CriticCase, ...]:
    requested = [i.strip() for v in ids for i in v.split(",") if i.strip()]
    if requested:
        by_id = {c.case_id: c for c in CLEAN_CONTROLS}
        missing = [i for i in requested if i not in by_id]
        if missing:
            raise ValueError(f"unknown control id(s): {', '.join(missing)}")
        selected = tuple(by_id[i] for i in requested)
    else:
        selected = CLEAN_CONTROLS
    return selected[:limit] if limit is not None else selected


def _run_one(case: CriticCase, out_dir: Path, client, settings: dict) -> ControlResult:
    started = time.perf_counter()
    case_dir = out_dir / case.case_id
    step_path = build_control_case(case, case_dir)
    sheet = contact_sheet(render_views(
        step_path, case_dir / "renders"), case_dir / "sheet.png")
    res = critique_renders(case.requirement, sheet,
                           client=client, settings=settings)
    high = any(f.severity == "high" for f in res.findings)
    return ControlResult(
        case_id=case.case_id, status=res.status, high_severity_flagged=high,
        findings=[f.to_dict() for f in res.findings], error=_safe_text(res.error),
        elapsed_seconds=time.perf_counter() - started, raw_reply=_safe_text(res.raw_reply))


def _render_report(results: list[ControlResult], score: dict) -> str:
    lines = [
        "# Visual Critic Clean-Control Benchmark (ADR-0025)", "",
        "| case_id | status | high_fp | findings | seconds |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(f"| {r.case_id} | {r.status} | {r.high_severity_flagged} "
                     f"| {len(r.findings)} | {r.elapsed_seconds:.1f} |")
    lines += [
        "",
        f"Total={score['total']} (min {score['min_controls']}) "
        f"FP={score['fp']} TN={score['tn']} Errors={score['errors']}",
        f"false_positive_rate={score['false_positive_rate']:.4f} (max {score['fp_rate_max']:.2f})",
        f"GATE: {'PASS' if score['gate'] else 'FAIL'}",
    ]
    return "\n".join(lines) + "\n"


def _status_tag(res: ControlResult) -> str:
    if res.status == "error":
        return "ERROR"
    return "FP" if res.high_severity_flagged else "PASS"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--case", action="append",
                        default=[], metavar="CASE_ID")
    args = parser.parse_args(argv)
    try:
        cases = _select_cases(args.case, args.limit)
    except ValueError as exc:
        parser.error(str(exc))
    args.out.mkdir(parents=True, exist_ok=True)
    if args.dry_run:
        client = _DryClient()
        settings = {"model": "critic-dry", "max_input_tokens": 20000,
                    "max_output_tokens": 4000, "image_token_estimate": 1500}
    else:
        from aturb.agent.config import vision_settings
        from aturb.agent.model import vision_client_from_config
        cfg = load_config(args.config)
        settings = vision_settings(cfg)
        client = vision_client_from_config(cfg)
    results: list[ControlResult] = []
    for idx, case in enumerate(cases, start=1):
        started = time.perf_counter()
        try:
            res = _run_one(case, args.out, client, settings)
        except Exception as exc:
            res = ControlResult(case.case_id, "error", False, [], _safe_text(exc),
                                time.perf_counter() - started)
        results.append(res)
        tag = _status_tag(res)
        print(
            f"[{idx}/{len(cases)}] {res.case_id} -> {tag} ({res.elapsed_seconds:.1f}s)",
            flush=True,
        )
    score = score_controls(results)
    report = _render_report(results, score)
    (args.out / "critic_controls_report.md").write_text(report, encoding="utf-8")
    (args.out / "critic_controls_results.json").write_text(
        json.dumps({"score": score, "results": [
                   r.__dict__ for r in results]}, indent=2),
        encoding="utf-8")
    print(report)
    return 0 if score["gate"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
