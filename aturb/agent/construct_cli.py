"""Thin command-line client for incremental construction."""

from __future__ import annotations

from pathlib import Path

from aturb.agent.construct_plan import MAX_PLAN_STEPS, load_plan
from aturb.agent.types import AgentError
from aturb.config import ConfigError, active_pack, timeout_s
from aturb.packs import PackError, discover, load_runner

DEFAULT_PART_ID = "part0001"  # starting default


def add_construct_parser(subparsers) -> None:
    parser = subparsers.add_parser("construct")
    parser.add_argument("--prompt", default=None)
    parser.add_argument("--prompt-file", type=Path, default=None)
    parser.add_argument("--part-id", default=DEFAULT_PART_ID)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", default=None)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--plan-file", type=Path, default=None)
    parser.add_argument("--max-steps", type=int, default=MAX_PLAN_STEPS)
    parser.add_argument("--no-render", action="store_true")
    critic = parser.add_mutually_exclusive_group()
    critic.add_argument("--critic", dest="critic", action="store_true",
                        help="enable visual review using the configured vision fallback")
    critic.add_argument("--no-critic", dest="critic", action="store_false",
                        help="disable visual review and critic-driven repair")
    parser.set_defaults(critic=None)


def run_construct_command(args, cfg, packs_root, client_factory) -> int:
    """Resolve one construction request and return its exit code."""
    if bool(args.prompt) == bool(args.prompt_file) and not args.plan_file:
        print("supply exactly one of --prompt or --prompt-file")
        return 2
    if args.prompt and args.prompt_file:
        print("--prompt and --prompt-file are mutually exclusive")
        return 2
    if args.max_steps < 1:
        print("--max-steps must be at least 1")
        return 2
    try:
        plan = load_plan(args.plan_file) if args.plan_file else None
        requirement = _requirement(args, plan)
        if not requirement.strip():
            print("a prompt or a non-empty plan summary is required")
            return 2
        settings = _settings(cfg)
        name = active_pack(cfg)
        manifests = discover(packs_root)
        if name not in manifests:
            raise PackError(f"unknown pack {name!r}")
        runner = load_runner(name, cfg, packs_root)
        client = client_factory(settings)
        critic_client = None
        critic_options = {}
        if not args.plan_only and getattr(args, "critic", None) is not False:
            from aturb.agent.config import configured_critic
            critic_client, critic_options = configured_critic(
                cfg, explicit=getattr(args, "critic", None) is True)
        from aturb.agent.construct import construct_part
        result = construct_part(
            requirement, args.part_id, Path(
                args.out), client, runner, settings,
            manifests[name], plan=plan, plan_only=args.plan_only,
            timeout_s=timeout_s(cfg), render_views=not args.no_render,
            max_steps=args.max_steps, critic_client=critic_client,
            critic_settings=critic_options)
    except (AgentError, ConfigError, PackError, OSError, ValueError) as exc:
        print(str(exc))
        return 2
    print(format_construct_report(result))
    return 0 if result.passed else 1


def _requirement(args, plan) -> str:
    if args.prompt_file:
        return args.prompt_file.read_text(encoding="utf-8")
    if args.prompt:
        return args.prompt
    return plan.summary if plan is not None else ""


def _settings(cfg: dict) -> dict:
    from aturb.agent.config import agent_settings
    return agent_settings(cfg)


def format_construct_report(result) -> str:
    """Return a concise report without exposing source or geometry values."""
    lines = [f"Status: {result.status}", f"Stop reason: {result.stop_reason}",
             f"Part: {result.part_id}",
             f"Steps completed: {result.steps_completed} / {result.total_steps}",
             f"Active revision: {result.active_revision or 'none'}",
             f"Tokens: {result.input_tokens} in / {result.output_tokens} out",
             f"Cost (USD): {result.cost_usd:.6f}"]
    if result.plan is not None:
        lines.append(f"Plan steps: {len(result.plan.steps)}")
    for step in result.steps:
        lines.append(
            f"  {step.step_id}: {step.status} revision={step.revision_id or 'none'} "
            f"tokens={step.input_tokens}/{step.output_tokens} "
            f"ratio={step.output_tokens_ratio:.4f} lines={step.source_lines}")
    if result.failed_step:
        lines.append(f"Failed step: {result.failed_step}")
    if result.error:
        lines.append(f"Error: {result.error}")
    lines.append(f"Result: {result.result_file}")
    return "\n".join(lines)
