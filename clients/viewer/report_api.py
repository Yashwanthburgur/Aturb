"""Self-contained static HTML receipt report of one revision (P27-01).

``/api/report/{rev}.html`` answers one offline, printable HTML document of a
revision — measured STEP facts, flat pattern, change report, construction
steps and up to four PNG renders as data URIs — with no external reference
at all, so it works offline when saved to disk. Every dynamic string is
HTML escaped, and the ADR-0024 Grounded-UI Honesty Rule is enforced in the
construction steps.
"""

from __future__ import annotations

import base64
import html
import re
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

from aturb.agent.change_report import read_change_report
from aturb.agent.revisions import MANIFEST_FILE_NAME, RevisionError, load_history
from aturb.workspace.paths import PathEscapeError, resolve_inside
from clients.viewer.http_utils import ApiError
from clients.viewer.pending_files import render_names
from clients.viewer.workspace import (
    LoadedWorkspace,
    WorkspaceError,
    resolve_workspace_path,
)

if TYPE_CHECKING:
    from clients.viewer.server import ViewerHandler

REPORT_PREFIX = "/api/report/"
INTENT_UNMEASURED_LABEL = "Intent — not measured"
MAX_REPORT_RENDERS = 4  # starting default
MAX_RENDER_BYTES = 5 * 1024 * 1024  # starting default
_REV_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")

STYLE = """<style>
body { font-family: Georgia, serif; margin: 2rem auto; max-width: 60rem; padding: 0 1rem; }
h1 { font-size: 1.5rem; border-bottom: 2px solid #1a1a1a; }
h2 { font-size: 1.15rem; margin-top: 1.6rem; border-bottom: 1px solid #999; }
table { border-collapse: collapse; margin: .4rem 0; }
th, td { border: 1px solid #999; padding: .25rem .6rem; text-align: left; font-size: .92rem; }
th { background: #f0f0f0; }
.badge { border: 1px solid #1a1a1a; border-radius: 3px; padding: 0 .45rem; }
figure { margin: .6rem 0; } img { max-width: 100%; border: 1px solid #999; }
@media print { body { margin: 0; } }
</style>"""


def _parse_report_target(remainder: str) -> str:
    """Return the revision id of one report target, or refuse it with 404."""
    rev = remainder[:-len(".html")] if remainder.endswith(".html") else ""
    if (not rev or "/" in rev or "\\" in rev or ".." in rev
            or not _REV_TOKEN_RE.fullmatch(rev)):
        raise ApiError(404, "report not found")
    return rev


def _resolve_revision_folder(
        workspace: LoadedWorkspace, rev: str) -> tuple[str, Path, dict]:
    """Return the label, folder and manifest of one revision of a workspace."""
    if workspace.empty:
        raise ApiError(404, "no revision available for report")
    if rev == "active" or rev == (workspace.active_revision or ""):
        return (workspace.active_revision or "active", Path(workspace.root),
                dict(workspace.manifest))
    root = Path(workspace.history_root or workspace.root)
    try:
        history = load_history(root)
        entry = next(item for item in history.revisions if item.id == rev)
    except (RevisionError, StopIteration) as exc:
        raise ApiError(404, f"unknown revision: {rev}") from exc
    try:
        folder = resolve_inside(root, entry.rel_dir)
        with (folder / MANIFEST_FILE_NAME).open("rb") as handle:
            manifest = tomllib.load(handle)
    except (PathEscapeError, OSError, ValueError) as exc:
        raise ApiError(404, f"unknown revision: {rev}") from exc
    return rev, folder, manifest


def _measured_step_facts(rev_folder: Path, manifest: dict) -> dict | None:
    """Measure the declared STEP of a revision, or None when it cannot be read."""
    from aturb.verify.engineering import analyze_step
    from aturb.verify.step import load_step
    step_rel = manifest.get("step_file")
    if not isinstance(step_rel, str) or not step_rel.strip():
        return None
    try:
        step_path = resolve_workspace_path(rev_folder, step_rel)
        facts = analyze_step(step_path).to_dict()
        model = load_step(step_path)
        facts["solid_count"] = len(model.solids)
        facts["face_count"] = len(model.faces)
        facts["edge_count"] = len(model.edges)
    except Exception:
        # A measurement is advisory: it never stops the report.
        return None
    return facts


def _load_change_report(rev_folder: Path) -> dict | None:
    """Return the change report of a revision as a plain dict, or None."""
    try:
        report = read_change_report(rev_folder)
    except RevisionError:
        return None
    return None if report is None else report.to_dict()


def _embedded_renders(rev_folder: Path, manifest: dict) -> list[tuple[str, str]]:
    """Return up to four declared renders as (view, data URI) pairs, sheet first."""
    views = render_names(manifest)
    if "sheet" in views:
        views = ["sheet"] + [view for view in views if view != "sheet"]
    embedded: list[tuple[str, str]] = []
    for view in views[:MAX_REPORT_RENDERS]:
        renders = manifest.get("renders")
        rel = renders.get(view) if isinstance(renders, dict) else None
        if not isinstance(rel, str) or not rel.strip():
            continue
        try:
            target = resolve_workspace_path(rev_folder, rel)
            if (target.suffix.lower() != ".png" or not target.is_file()
                    or target.stat().st_size > MAX_RENDER_BYTES):
                continue
            embedded.append((view, "data:image/png;base64,"
                             + base64.b64encode(target.read_bytes())
                             .decode("ascii")))
        except (WorkspaceError, OSError):
            continue
    return embedded


def render_receipt_html(
        rev_label: str, manifest: dict, *, engineering: dict | None = None,
        change_report: dict | None = None,
        renders: Sequence[tuple[str, str]] = ()) -> str:
    """Return the self-contained HTML receipt of one revision."""
    part_id = str(manifest.get("part_id", "part"))
    pairs = [("Part", part_id), ("Revision", rev_label)]
    for key, label in (("cad_engine", "CAD engine"), ("pack", "CAD engine"),
                       ("instruction", "Instruction"), ("timestamp", "Generated")):
        value = manifest.get(key)
        if isinstance(value, str) and value.strip():
            pairs.append((label, value.strip()))
    head = (f"<section><h1>ATURB Build Receipt</h1>"
            f"<p><span class=\"badge\">{_esc(manifest.get('status', 'unknown'))}</span></p>"
            f"{_table(['Field', 'Value'], pairs)}</section>")
    geo = "<section><h2>Measured STEP Geometry</h2>"
    if not isinstance(engineering, dict):
        geo += "<p>Not measured — no STEP facts available.</p></section>"
    else:
        bbox = engineering.get("bbox_size")
        rows = [("Bounding box (mm)", " x ".join(_measured(v) for v in bbox)
                 if isinstance(bbox, (list, tuple)) else "—")] + [
            (name, _measured(engineering.get(key))) for name, key in (
                ("Volume (mm^3)", "volume"), ("Surface area (mm^2)", "surface_area"),
                ("Solids", "solid_count"), ("Faces", "face_count"),
                ("Edges", "edge_count"), ("Holes", "hole_count"))]
        geo += _table(["Field", "Value"], rows)
        hole_rows = [[_measured(hole.get("diameter")), _measured(hole.get("x")),
                      _measured(hole.get("y"))]
                     for hole in manifest.get("holes") or []
                     if isinstance(hole, dict)]
        geo += (_table(["Diameter (mm)", "X (mm)", "Y (mm)"], hole_rows, "Holes")
                + "</section>")
    flat = manifest.get("flat_pattern")
    flat_html = ""
    if isinstance(flat, dict):
        flat_rows = [("Method", str(flat.get("method", "—")))] + [
            (name, _measured(flat.get(key))) for name, key in (
                ("Blank length (mm)", "flat_length_mm"),
                ("Blank width (mm)", "flat_width_mm"), ("Thickness (mm)", "thickness_mm"),
                ("Bends", "bend_count"), ("K-factor", "k_factor"))]
        flat_html = (f"<section><h2>Flat Pattern</h2>"
                     f"{_table(['Field', 'Value'], flat_rows)}</section>")
    report_html = ""
    if isinstance(change_report, dict):
        def advisory(entry: object) -> str:
            """Return one drift advisory as one readable line."""
            if not isinstance(entry, dict):
                return str(entry)
            return (str(entry.get("message"))
                    or f"{entry.get('param', '')}: {entry.get('before', '')} "
                    f"-> {entry.get('after', '')}")
        body = (_table(["Name", "Before", "After"],
                       change_report.get("param_changes"), "Parameter changes")
                + _table(["Fact", "Before", "After"],
                         change_report.get("fact_changes"), "Measured fact changes")
                + _list_block("Drift advisories",
                              change_report.get("drift_advisories"), advisory)
                + _list_block("Warnings", change_report.get("warnings"), str))
        report_html = (f"<section><h2>Change Report & Drift Advisories</h2>"
                       f"{body or '<p>No changes recorded.</p>'}</section>")
    steps_html = ""
    steps = manifest.get("steps")
    if isinstance(steps, list) and steps:
        def step_label(step: dict) -> str:
            """Return the honest status label of one step (ADR-0024)."""
            checks = step.get("measured_checks")
            outcomes = [check.get("passed") for check in checks
                        if isinstance(check, dict)] if isinstance(checks, list) else []
            if any(value is False for value in outcomes):
                return "Measured — failed"
            return ("Measured — passed"
                    if outcomes and all(value is True for value in outcomes)
                    else INTENT_UNMEASURED_LABEL)
        items = []
        for index, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            name = str(step.get("title") or step.get(
                "step_id") or f"step {index}")
            focus = str(step.get("verify_focus") or "").strip()
            items.append(f"<li><strong>{_esc(name)}</strong> — "
                         f"<span class=\"badge\">{_esc(step_label(step))}</span>"
                         + (f"<br><small>{_esc(focus)}</small>" if focus else "")
                         + "</li>")
        steps_html = (f"<section><h2>Construction Steps</h2>"
                      f"<ol>{''.join(items)}</ol></section>") if items else ""
    figures = "".join(
        f"<figure><img src=\"{_esc(uri)}\" alt=\"{_esc(view)} view\">"
        f"<figcaption>{_esc(view)}</figcaption></figure>"
        for view, uri in renders)
    figures = (f"<section><h2>Embedded Renders</h2>{figures}</section>"
               if figures else "")
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            f"<title>{_esc(f'ATURB receipt — {part_id} @ {rev_label}')}</title>\n"
            f"{STYLE}\n</head>\n<body>\n"
            f"{head}{geo}{flat_html}{report_html}{steps_html}{figures}"
            "</body>\n</html>\n")


def _table(headers: Sequence[str], rows: object, caption: str = "") -> str:
    """Return one HTML table of the well-formed rows, or '' when it has none."""
    if not isinstance(rows, (list, tuple)) or not any(
            isinstance(row, (list, tuple)) for row in rows):
        return ""
    head = "".join(f"<th>{_esc(name)}</th>" for name in headers)
    body = "".join("<tr>" + "".join(f"<td>{_esc(cell)}</td>" for cell in row)
                   + "</tr>" for row in rows if isinstance(row, (list, tuple)))
    label = f"<h3>{_esc(caption)}</h3>" if caption else ""
    return f"{label}<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _list_block(caption: str, entries: object, render) -> str:
    """Return one bulleted list of rendered entries, or '' when empty."""
    if not isinstance(entries, (list, tuple)):
        return ""
    items = "".join(f"<li>{_esc(render(entry))}</li>" for entry in entries)
    return f"<h3>{_esc(caption)}</h3><ul>{items}</ul>" if items else ""


def _esc(value: object) -> str:
    """Return a value escaped for safe HTML text and attribute use."""
    return html.escape(str(value), quote=True)


def _measured(value: object) -> str:
    """Return one measured number or count as text, or a dash when absent."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return f"{value:.3f}" if isinstance(value, float) else str(value)


def get_report(handler: ViewerHandler, remainder: str) -> None:
    """Answer one self-contained HTML receipt of one revision."""
    rev = _parse_report_target(remainder)
    download = parse_qs(urlsplit(handler.path).query).get("download", [""])[0]
    rev_label, rev_folder, manifest = _resolve_revision_folder(
        handler.viewer.workspace, rev)
    document = render_receipt_html(
        rev_label, manifest, engineering=_measured_step_facts(
            rev_folder, manifest),
        change_report=_load_change_report(rev_folder),
        renders=_embedded_renders(rev_folder, manifest))
    handler._send_bytes(
        200, document.encode("utf-8"), "text/html; charset=utf-8",
        extra_headers={"Content-Disposition":
                       f'{"attachment" if download == "1" else "inline"};'
                       f' filename="aturb_report_{rev_label}.html"'})
