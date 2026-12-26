"""Thin command-line client for drawing spec intake and confirmation."""

from __future__ import annotations

from pathlib import Path

from aturb.agent.config import has_explicit_vision_config, reader_settings
from aturb.agent.spec import confirm_spec, load_spec, render_spec_markdown, save_spec
from aturb.agent.spec_check import verify_result_manifest
from aturb.agent.spec_read import read_drawing
from aturb.agent.trace import TraceRecorder
from aturb.agent.types import AgentError
from aturb.config import ConfigError, load_config


def add_spec_parser(subparsers) -> None:
    parser = subparsers.add_parser("spec")
    commands = parser.add_subparsers(dest="spec_action", required=True)
    read = commands.add_parser("read")
    read.add_argument("image", type=Path)
    read.add_argument("--out", type=Path, required=True)
    read.add_argument("--config", default=None)
    read.add_argument("--passes", type=int, default=2)
    read.add_argument("--allow-agent-fallback", action="store_true")
    for name in ("show", "check"):
        command = commands.add_parser(name)
        command.add_argument("directory", type=Path)
    confirm = commands.add_parser("confirm")
    confirm.add_argument("directory", type=Path)
    confirm.add_argument("--set", dest="overrides",
                         action="append", default=[])
    confirm.add_argument("--answer", dest="answers",
                         action="append", default=[])
    confirm.add_argument("--allow-unresolved", action="store_true")


def _pairs(items, option: str) -> dict[str, str]:
    result = {}
    for item in items:
        key, separator, value = item.partition("=")
        if not separator or not key.strip() or not value.strip():
            raise ValueError(f"{option} requires non-empty key=value entries")
        result[key.strip()] = value.strip()
    return result


def _read(args, client_factory) -> int:
    try:
        cfg = load_config(Path(args.config) if args.config else None)
        if not args.allow_agent_fallback and not has_explicit_vision_config(cfg):
            print(
                "spec read requires explicit [agent.vision] config or --allow-agent-fallback")
            return 2
        settings = reader_settings(cfg)
        if client_factory is None:
            from aturb.agent.model import reader_client_from_config
            client = reader_client_from_config(cfg)
        else:
            client = client_factory(settings)
        result = read_drawing(args.image, args.out, client=client, settings=settings,
                              passes=args.passes, trace=TraceRecorder(args.out))
    except (AgentError, ConfigError, OSError, ValueError) as exc:
        print(str(exc))
        return 2
    if result.status != "ok" or result.spec is None:
        print(result.error or "drawing read failed")
        return 1
    spec = result.spec
    print(f"Status: {spec.status}")
    print(f"Summary: {spec.summary}")
    print(f"Dimensions: {len(spec.dimensions)}")
    for issue in result.issues:
        print(f"{issue.severity.upper()} {issue.code}: {issue.message}")
    for item in spec.unresolved_unknowns:
        print(f"OPEN {item.id} ({item.field}): {item.question}")
    print(f"Spec TOML: {result.spec_toml_path}")
    print(f"Spec Markdown: {result.spec_md_path}")
    return 0


def _show(args) -> int:
    try:
        markdown_path = args.directory / "spec.md"
        if markdown_path.is_file():
            text = markdown_path.read_text(encoding="utf-8")
        else:
            text = render_spec_markdown(load_spec(args.directory))
    except (OSError, UnicodeError, ValueError) as exc:
        print(str(exc))
        return 2
    print(text, end="" if text.endswith("\n") else "\n")
    return 0


def _confirm(args) -> int:
    try:
        spec = load_spec(args.directory)
    except (OSError, ValueError) as exc:
        print(str(exc))
        return 2
    try:
        overrides = _pairs(args.overrides, "--set")
        answers = _pairs(args.answers, "--answer")
    except ValueError as exc:
        print(str(exc))
        return 2
    try:
        confirmed = confirm_spec(spec, overrides=overrides, answers=answers,
                                 allow_unresolved=args.allow_unresolved)
    except ValueError as exc:
        print(str(exc))
        return 1
    try:
        save_spec(confirmed, args.directory)
    except OSError as exc:
        print(str(exc))
        return 2
    print(f"Status: {confirmed.status}")
    print(f"Unresolved unknowns: {len(confirmed.unresolved_unknowns)}")
    return 0


def _check(args) -> int:
    result_path = args.directory / "result.toml"
    if not result_path.is_file():
        print(f"missing result manifest: {result_path}")
        return 2
    try:
        spec = load_spec(args.directory)
        if spec.status != "confirmed":
            print("spec check requires a confirmed spec")
            return 2
        results = verify_result_manifest(spec, result_path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc))
        return 2
    for result in results:
        verdict = "PASS" if result.passed else "FAIL"
        print(
            f"{verdict} {result.name}: expected={result.expected} actual={result.actual}")
    return 0 if all(result.passed for result in results) else 1


def run_spec_command(args, *, client_factory=None) -> int:
    """Dispatch one spec action; the factory is an offline test seam."""
    if args.spec_action == "read":
        return _read(args, client_factory)
    if args.spec_action == "show":
        return _show(args)
    if args.spec_action == "confirm":
        return _confirm(args)
    if args.spec_action == "check":
        return _check(args)
    return 2
