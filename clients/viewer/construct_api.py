"""The incremental-construction endpoint of the viewer client.

The endpoint builds a part step by step from a natural-language prompt,
using the same core the command line uses. The service resolves the
configuration, the pack, the runner and the model client when a request
arrives, never when the viewer starts, and it shares the lock of the
generation service so a construction never races an edit or a generation.
Every answer is sanitized: the paths of the host are stripped and the
credential of the environment is redacted.
"""

from __future__ import annotations

import re
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from email.message import Message
from io import BufferedIOBase
from pathlib import Path

from aturb.agent.config import agent_settings, read_api_key
from aturb.agent.construct_plan import MAX_PLAN_STEPS
from aturb.agent.model import HttpModelClient
from aturb.agent.types import ModelClient
from aturb.config import active_pack, load_config, timeout_s
from aturb.packs import default_packs_root, discover, load_runner
from clients.viewer.generate_api import validate_local_request
from clients.viewer.http_utils import (
    MAX_BODY_BYTES as MAX_BODY_BYTES,
)
from clients.viewer.http_utils import (
    ApiError,
    SafeModelClient,
    configured_secrets,
    read_json_object,
    sanitize_message,
)
from clients.viewer.pending_files import render_names
from clients.viewer.spec_api import confirmed_spec_requirement, spec_check_dicts
from clients.viewer.workspace import LoadedWorkspace, load_workspace
from clients.viewer.workspace_swap import (
    MANAGED_DIRS,
    MANAGED_FILES,
    replace_managed_entries,
)

NO_CONSTRUCT_HANDLER = "construction is not available"
BUSY_MESSAGE = "another construction is already running"
UNANSWERED = "the request could not be answered"
DEFAULT_PART_ID = "part0001"  # starting default
PART_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

ConstructHandler = Callable[[LoadedWorkspace, dict],
                            tuple[LoadedWorkspace | None, dict]]

construct_part = None  # starting default


def _load_construct_part():
    """Resolve the construction entry point only when a request arrives."""
    global construct_part
    if construct_part is None:
        from aturb.agent.construct import construct_part as implementation
        construct_part = implementation
    return construct_part


@dataclass(frozen=True)
class ConstructOutcome:
    """What one construction produced: the status, the body and the workspace."""

    status: int
    payload: dict
    workspace: LoadedWorkspace | None = None


def read_construct_request(headers: Message[str, str], rfile: BufferedIOBase,
                           bound_port: int, handler: ConstructHandler | None) -> dict:
    """Read and validate one construct request, or refuse the request.

    The order is fixed: the local host and origin, then the handler, then the
    length of the body, and only then the body. A refusal never reads it.
    """
    reason = validate_local_request(
        headers.get("Host"), headers.get("Origin"), bound_port)
    if reason is not None:
        raise ApiError(403, reason)
    if handler is None:
        raise ApiError(503, NO_CONSTRUCT_HANDLER)
    return _validate_payload(read_json_object(headers, rfile))


def _validate_payload(payload: dict) -> dict:
    """Return the validated construct options, or raise a 400."""
    use_spec = payload.get("use_confirmed_spec", False)
    prompt = payload.get("prompt")
    if not isinstance(use_spec, bool):
        raise ApiError(400, "the use_confirmed_spec must be a boolean")
    if prompt is not None and not isinstance(prompt, str):
        raise ApiError(400, "the prompt must be a string")
    if use_spec and isinstance(prompt, str) and prompt.strip():
        raise ApiError(
            400, "the prompt cannot be combined with use_confirmed_spec")
    if not use_spec and (not isinstance(prompt, str) or not prompt.strip()):
        raise ApiError(400, "the prompt is missing or empty")
    prompt_value = "" if use_spec or prompt is None else prompt.strip()
    part_id = payload.get("part_id", DEFAULT_PART_ID)
    if not isinstance(part_id, str) or not part_id.strip():
        raise ApiError(400, "the part_id is missing or empty")
    part_id = part_id.strip()
    if not PART_ID_RE.fullmatch(part_id):
        raise ApiError(400, "the part_id is not a safe name")
    max_steps = payload.get("max_steps", MAX_PLAN_STEPS)
    if isinstance(max_steps, bool) or not isinstance(max_steps, int):
        raise ApiError(400, "the max_steps must be an integer")
    if max_steps < 2 or max_steps > MAX_PLAN_STEPS:
        raise ApiError(
            400, f"the max_steps must be between 2 and {MAX_PLAN_STEPS}")
    plan_only = payload.get("plan_only", False)
    if not isinstance(plan_only, bool):
        raise ApiError(400, "the plan_only must be a boolean")
    render_views = payload.get("render_views", True)
    if not isinstance(render_views, bool):
        raise ApiError(400, "the render_views must be a boolean")
    return {"prompt": prompt_value, "part_id": part_id, "max_steps": max_steps,
            "plan_only": plan_only, "render_views": render_views, "use_confirmed_spec": use_spec}


def run_construct(handler: ConstructHandler | None, workspace: LoadedWorkspace,
                  options: dict) -> ConstructOutcome:
    """Run one construction; busy is 409, refused is 422 and failure is 500."""
    if handler is None:
        return ConstructOutcome(503, {"error": NO_CONSTRUCT_HANDLER})
    try:
        loaded, payload = handler(workspace, options)
    except ApiError as exc:
        return ConstructOutcome(exc.status, {"error": exc.message})
    except Exception:
        return ConstructOutcome(500, {"error": UNANSWERED})
    return ConstructOutcome(200, payload, loaded)


class ConstructService:
    """Resolve construction seams on demand and serialize mutations."""

    def __init__(self, *, config_loader: Callable[[], dict] = load_config,
                 config_path: Path | None = None,
                 packs_root: Path | None = None,
                 client_factory: Callable[[dict, str],
                                          ModelClient] | None = None,
                 lock: threading.Lock | None = None,
                 trace_buffer=None) -> None:
        """Take the seams the tests replace and the lock the services share."""
        self._config_loader = config_loader
        self._config_path = (Path(config_path)
                             if config_path is not None else None)
        self._packs_root = (Path(packs_root) if packs_root is not None
                            else default_packs_root())
        self._client_factory = client_factory or _default_client_factory
        self._lock = lock if lock is not None else threading.Lock()
        self._trace_buffer = trace_buffer

    def __call__(self, workspace: LoadedWorkspace, options: dict
                 ) -> tuple[LoadedWorkspace | None, dict]:
        """Construct one part into the workspace and return the outcome."""
        if not self._lock.acquire(blocking=False):
            raise ApiError(409, BUSY_MESSAGE)
        try:
            return self._construct(workspace, options)
        finally:
            self._lock.release()

    def _construct(self, workspace: LoadedWorkspace, options: dict
                   ) -> tuple[LoadedWorkspace | None, dict]:
        """Build in staging, then swap and reload the verified workspace."""
        base_root = _base_root(workspace)
        requirement, spec = (confirmed_spec_requirement(base_root)
                             if options.get("use_confirmed_spec") else (options["prompt"], None))
        settings: dict | None = None
        try:
            cfg = self._load_config()
            settings = agent_settings(cfg)
            name = active_pack(cfg)
            manifests = discover(self._packs_root)
            if name not in manifests:
                raise ApiError(422, "the active pack is not installed")
            runner = load_runner(name, cfg, self._packs_root)
            seconds = timeout_s(cfg)
            api_key = read_api_key(settings)
            client = self._client_factory(settings, api_key)
            client = SafeModelClient(
                client, configured_secrets(settings) + (api_key,))
            from aturb.agent.config import configured_critic
            critic_client, critic_options = configured_critic(cfg)
            if critic_client is not None:
                critic_client = SafeModelClient(
                    critic_client, configured_secrets(critic_options))
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError(422, sanitize_message(str(exc), settings)) from None
        with tempfile.TemporaryDirectory(prefix="aturb-construct-") as staging:
            staging_root = Path(staging)
            try:
                result = _load_construct_part()(
                    requirement, options["part_id"], staging_root, client,
                    runner, settings, manifests[name], timeout_s=seconds,
                    render_views=options["render_views"], critic_client=critic_client,
                    critic_settings=critic_options,
                    max_steps=options["max_steps"], plan_only=options["plan_only"])
            except Exception as exc:
                raise ApiError(422, sanitize_message(
                    str(exc), settings)) from None
            payload = _payload(result, settings)
            if spec is not None:
                payload["spec_checks"] = []
            if options["plan_only"] or result.steps_completed == 0:
                # The prior workspace stays untouched; the staging folder is dropped.
                payload["renders"] = _renders_of(base_root)
                return None, payload
            try:
                replace_managed_entries(
                    base_root, staging_root, MANAGED_FILES, MANAGED_DIRS)
            except OSError as exc:
                raise ApiError(422, sanitize_message(
                    str(exc), settings)) from None
        try:
            loaded = load_workspace(base_root)
        except Exception as exc:
            raise ApiError(422, sanitize_message(str(exc), settings)) from None
        payload["renders"] = render_names(loaded.manifest)
        if spec is not None:
            payload["spec_checks"] = spec_check_dicts(
                spec, base_root / "result.toml")
        return loaded, payload

    def _load_config(self) -> dict:
        """Return the command-line configuration path when one was given."""
        if self._config_path is not None:
            return load_config(self._config_path)
        return self._config_loader()


def _payload(result, settings: dict | None) -> dict:
    """Return the deterministic JSON payload of one construction result."""
    plan = result.plan
    return {
        "ok": result.passed,
        "status": result.status,
        "passed": result.passed,
        "part_id": result.part_id,
        "active_revision": result.active_revision,
        "steps_completed": result.steps_completed,
        "total_steps": result.total_steps,
        "failed_step": result.failed_step,
        "stop_reason": result.stop_reason,
        "error": sanitize_message(result.error, settings),
        "plan": None if plan is None else {
            "summary": plan.summary,
            "steps": [{"step_id": step.step_id, "title": step.title,
                       "instruction": step.instruction,
                       "verify_focus": step.verify_focus}
                      for step in plan.steps]},
        "steps": [{"step_id": step.step_id, "title": step.title,
                   "status": step.status, "revision_id": step.revision_id,
                   "attempts": step.attempts, "input_tokens": step.input_tokens,
                   "output_tokens": step.output_tokens,
                   "final_output_tokens": step.final_output_tokens,
                   "output_tokens_ratio": step.output_tokens_ratio,
                   "source_lines": step.source_lines, "cost_usd": step.cost_usd,
                   "stop_reason": step.stop_reason,
                   "error": sanitize_message(step.error, settings)}
                  for step in result.steps],
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_usd": result.cost_usd,
    }


def _renders_of(base_root: Path) -> list[str]:
    try:
        return render_names(load_workspace(base_root).manifest)
    except Exception:
        return []


def _base_root(workspace: LoadedWorkspace) -> Path:
    """Return the folder that owns the history of a workspace."""
    return Path(workspace.history_root or workspace.root)


def _default_client_factory(settings: dict, api_key: str) -> ModelClient:
    """Build the model client of the configuration, on the server only."""
    return HttpModelClient.from_settings(settings, api_key)
