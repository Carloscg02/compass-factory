"""FastAPI/Starlette HTTP + SSE input adapter for Compass Control Center."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import mimetypes
import secrets
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass, is_dataclass, replace
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, BinaryIO
from urllib.parse import unquote

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictInt, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route

from compass_factory.adapters.bots_api import build_bots_router
from compass_factory.adapters.chat_cards import build_cards_router
from compass_factory.adapters.chat_deliver import build_deliver_router
from compass_factory.adapters.chat_proxy import ChatLink, build_chat_router
from compass_factory.adapters.chat_schedule import Schedules
from compass_factory.adapters.chat_state import StateSource, build_state_router
from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.adapters.file_digest import cached_digest
from compass_factory.adapters.local_live_log import validate_task_id as validate_live_log_task_id
from compass_factory.adapters.mcp_door import MCP_PATH, McpDoor
from compass_factory.adapters.notifiers import JsonlFileNotifier, resolve_oob_notifiers
from compass_factory.adapters.sqlite_bots import SqliteBotStore
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.backlog import BacklogService
from compass_factory.core.backlog_link import content_rev
from compass_factory.core.bots import (
    BotDesk,
    OperatorCallbacks,
    _decision_fingerprint,
    _extract_expected_revision,
    _extract_risk_level,
)
from compass_factory.core.call_budget import BudgetStop, balance
from compass_factory.core.contract import (
    Agreement,
    dump_terms,
    find_errors,
    find_gaps,
    load_contract,
    parse_terms,
    read_block,
    within_agreement,
    without_block,
)
from compass_factory.core.criteria import active_acceptance_scenarios
from compass_factory.core.criterion_evidence import is_sha256_digest, project_criterion_evidence
from compass_factory.core.decision_gate import deserialize_human_decision
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import InvalidPipelineConfigError, InvalidStateTransitionError
from compass_factory.core.mcp_hitl import HitlGate, HitlMode, HitlTicket
from compass_factory.core.models import (
    UNSET,
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    BacklogSplitProposal,
    DiscoverySessionRecord,
    DiscoveryStatus,
    EvidenceArtifact,
    FactoryConfig,
    MergeAuthorizationError,
    NotificationEvent,
    RoleRoutingConfig,
    StepRunRecord,
    TaskRecord,
    TaskStatus,
    VerificationEvidence,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import UnknownRoleError, UnknownRunnerError
from compass_factory.core.retry import RetryIntegrityError
from compass_factory.core.review_breaker import CHECK_RUNNERS, failure_cause
from compass_factory.core.verification import (
    approval_summary_to_dict,
    build_approval_summary,
    deserialize_verification_evidence,
    verification_evidence_to_dict,
)
from compass_factory.core.workflows import (
    RUNTIME_KEY_ACTIVE_PRESET,
    RUNTIME_KEY_MAX_ORDER_CALLS,
    RUNTIME_KEY_ROLE_OVERRIDES,
    RUNTIME_SCOPE_GLOBAL,
    describe_effective_roles,
    deserialize_role_overrides,
    serialize_role_overrides,
)
from compass_factory.ports.artifact_store import (
    ArtifactNotFoundError,
    ArtifactSecurityError,
    ArtifactStorePort,
)
from compass_factory.ports.live_log import LiveLogEntry, LiveLogSecurityError, LiveLogSinkPort
from compass_factory.ports.notifier import NotifierPort
from compass_factory.ports.pr_delivery import PrDeliveryError
from compass_factory.ports.workflow_loader import WorkflowLoaderPort, WorkflowLoadError
from compass_factory.ports.worktree_manager import WorktreeError, WorktreeManagerPort

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MIN_AUTH_TOKEN_LENGTH = 16
DEFAULT_SESSION_TTL_SEC = 7 * 86400
ARTIFACT_CHUNK_BYTES = 64 * 1024
DEFAULT_SSE_REPLAY_LIMIT = 200
_PUBLIC_API_PATHS = frozenset({"/api/health", "/api/auth/login", "/api/auth/logout"})

_EXPLICIT_MIME_TYPES: dict[str, str] = {
    ".patch": "text/x-diff",
    ".diff": "text/x-diff",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".json": "application/json",
}

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class WebAuthConfigError(ValueError):
    """Raised when Web API auth configuration violates fail-closed security rules."""


@dataclass(slots=True)
class WebAppContext:
    """Explicit dependency bundle injected into create_web_app."""

    config: FactoryConfig
    config_loader: CascadeConfigLoader
    store: SqliteTaskStore
    orchestrator: SddPipelineOrchestrator
    discovery_service: DiscoveryService
    artifact_store: ArtifactStorePort
    live_log_sink: LiveLogSinkPort
    workflow_loader: WorkflowLoaderPort
    worktree_manager: WorktreeManagerPort
    events_path: Path
    auth_token: str | None = None
    insecure_dev: bool = False
    global_config_path: Path | None = None
    session_ttl_sec: int = DEFAULT_SESSION_TTL_SEC
    backlog_service: BacklogService | None = None
    chat: ChatLink | None = None
    notifier: NotifierPort | None = None
    hitl_gate: HitlGate | None = None


class _LoginRequest(BaseModel):
    token: str = ""


class _RoleOverrideBody(BaseModel):
    runner: NonEmptyStr
    model: NonEmptyStr


class _ModelSettingsPatchBody(BaseModel):
    active_preset: str | None = None
    clear_preset: bool = False
    role_overrides: dict[str, _RoleOverrideBody | None] | None = None
    reset_role_overrides: bool = False


class _CreateTaskBody(BaseModel):
    repo_alias: NonEmptyStr
    title: NonEmptyStr
    workflow_name: str | None = None
    model_preset: str | None = None
    role_overrides: dict[str, _RoleOverrideBody] | None = None
    pause_after_spec: bool = False
    enable_refuter: bool = False
    depends_on_task_id: str | None = None
    context_brief: str | None = None


class _ApproveBody(BaseModel):
    note: str | None = None
    merge: bool | None = None
    expected_revision: str | None = None
    expected_pr_url: str | None = None


class _DecideBody(BaseModel):
    option: int = 1

    def model_post_init(self, __context: Any) -> None:
        if self.option < 1:
            raise ValueError("Decision option must be >= 1.")


class _FeedbackBody(BaseModel):
    message: NonEmptyStr
    target_stage: str | None = None


class _CancelBody(BaseModel):
    reason: str | None = None


class _RetryBody(BaseModel):
    target_stage: str | None = None
    note: str | None = None
    role_overrides: dict[str, _RoleOverrideBody] | None = None
    requested_by: str | None = None
    worktree_recovery: str | None = None
    pause_id: StrictInt | None = None
    max_corrections: StrictInt | None = None


class _ContinueBody(BaseModel):
    note: str | None = None
    requested_by: str | None = None


class _BudgetSettingsPatchBody(BaseModel):
    max_order_calls: StrictInt = Field(ge=1, le=1000)


class _ParkBody(BaseModel):
    reason: str | None = None
    requested_by: str | None = None


class _ResolveBody(BaseModel):
    commit_ref: NonEmptyStr
    note: str | None = None
    pr_url: str | None = None
    prune_worktree: bool = True
    requested_by: str | None = None


class _AskBody(BaseModel):
    question: NonEmptyStr


class _CreateDiscoveryBody(BaseModel):
    repo_alias: NonEmptyStr
    initial_idea: NonEmptyStr
    chat_id: int = 0


class _DiscoveryMessageBody(BaseModel):
    message: NonEmptyStr


class _ContractPreviewBody(BaseModel):
    item_id: str | None = None
    session_id: str | None = None
    terms: dict[str, Any] | None = None


class _ContractBody(BaseModel):
    """Exactly what kband showed, and whether the person confirms it."""

    terms: dict[str, Any]
    digest: NonEmptyStr
    source_rev: NonEmptyStr
    confirm: bool = False

    def agreement(self) -> Agreement:
        # The only place that creates a confirmation, behind the web credential.
        return Agreement(self.terms, self.digest, self.source_rev, self.confirm, "web:operator")


class _DiscoveryConfirmBody(BaseModel):
    contract: _ContractBody | None = None
    pause_after_spec: bool = False
    enable_refuter: bool = False
    workflow_name: str | None = None
    model_preset: str | None = None
    role_overrides: dict[str, _RoleOverrideBody] | None = None


class _CreateBacklogItemBody(BaseModel):
    repo_alias: NonEmptyStr
    title: NonEmptyStr
    kind: BacklogItemKind = BacklogItemKind.FEATURE
    parent_id: str | None = None
    summary: str = ""
    details_md: str = ""
    priority: BacklogPriority = BacklogPriority.P2
    position: int = 0


class _UpdateBacklogItemBody(BaseModel):
    title: str | None = None
    summary: str | None = None
    details_md: str | None = None
    priority: BacklogPriority | None = None
    status: BacklogItemStatus | None = None
    kind: BacklogItemKind | None = None
    parent_id: str | None = None
    position: int | None = None


class _DiscussBacklogBody(BaseModel):
    chat_id: int = 0


class _LaunchBacklogBody(BaseModel):
    contract: _ContractBody | None = None
    workflow_name: str | None = None
    model_preset: str | None = None
    role_overrides: dict[str, _RoleOverrideBody] | None = None
    pause_after_spec: bool = False
    enable_refuter: bool = False
    depends_on_task_id: str | None = None


class _ImportBacklogBody(BaseModel):
    repo_alias: NonEmptyStr
    file_path: str | None = None


class _SaveDiscoveryToBacklogBody(BaseModel):
    title: str | None = None
    summary: str | None = None
    priority: BacklogPriority = BacklogPriority.P2
    kind: BacklogItemKind = BacklogItemKind.FEATURE
    parent_id: str | None = None


class _SplitProposalBody(BaseModel):
    title: NonEmptyStr
    summary: str = ""
    details_md: str = ""
    priority: BacklogPriority = BacklogPriority.P2
    criteria: tuple[str, ...] = ()
    allowed: tuple[str, ...] = ()


class _ApplyDiscoverySplitBody(BaseModel):
    phase_item_id: str | None = None
    proposals: list[_SplitProposalBody] | None = None


class _InFlightGuard:
    """Thread-safe per-key in-flight guard returning 409 on concurrent entry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[str] = set()

    @contextmanager
    def acquire_or_conflict(self, key: str, detail: str) -> Iterator[None]:
        with self._lock:
            if key in self._active:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
            self._active.add(key)
        try:
            yield
        finally:
            with self._lock:
                self._active.discard(key)


class _SessionCookieSigner:
    """Stateless HMAC-SHA256 session cookie signer with bounded revocation store."""

    def __init__(self, master_token: str, ttl_sec: int) -> None:
        self._signing_key = hmac.new(
            master_token.encode("utf-8"),
            b"compass-web-session-v1",
            hashlib.sha256,
        ).digest()
        self._ttl_sec = max(1, int(ttl_sec))
        self._revoked_lock = threading.Lock()
        self._revoked_nonces: dict[str, int] = {}

    def issue(self) -> str:
        exp = int(time.time()) + self._ttl_sec
        nonce = secrets.token_hex(16)
        payload = f"v1.{exp}.{nonce}"
        sig = hmac.new(self._signing_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def _parse_and_verify_signature(self, cookie_value: str | None) -> tuple[int, str] | None:
        if not cookie_value:
            return None
        parts = cookie_value.split(".")
        if len(parts) != 4:
            return None
        version, exp_raw, nonce, sig = parts
        if version != "v1" or not _is_ascii_digits(exp_raw) or not nonce or not sig:
            return None
        exp = int(exp_raw)
        if exp <= int(time.time()):
            return None
        payload = f"v1.{exp}.{nonce}"
        expected = hmac.new(
            self._signing_key,
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return exp, nonce

    def _prune_revoked_unlocked(self, now: int) -> None:
        expired = [nonce for nonce, exp in self._revoked_nonces.items() if exp <= now]
        for nonce in expired:
            self._revoked_nonces.pop(nonce, None)

    def revoke(self, cookie_value: str | None) -> None:
        parsed = self._parse_and_verify_signature(cookie_value)
        if parsed is None:
            return
        exp, nonce = parsed
        now = int(time.time())
        with self._revoked_lock:
            self._prune_revoked_unlocked(now)
            self._revoked_nonces[nonce] = exp

    def verify(self, cookie_value: str | None) -> bool:
        parsed = self._parse_and_verify_signature(cookie_value)
        if parsed is None:
            return False
        _, nonce = parsed
        now = int(time.time())
        with self._revoked_lock:
            self._prune_revoked_unlocked(now)
            return nonce not in self._revoked_nonces


def validate_web_auth_settings(
    *,
    host: str,
    auth_token: str | None,
    insecure_dev: bool,
) -> str | None:
    """Validate fail-closed Web API authentication requirements."""
    cleaned_token = auth_token.strip() if auth_token is not None else ""
    if cleaned_token:
        if len(cleaned_token) < MIN_AUTH_TOKEN_LENGTH:
            raise WebAuthConfigError(
                f"Web auth token must be at least {MIN_AUTH_TOKEN_LENGTH} characters."
            )
        return cleaned_token

    if not insecure_dev:
        raise WebAuthConfigError(
            "Web auth token is required (set token env var or pass --insecure-dev on loopback)."
        )

    normalized_host = host.strip().lower()
    if normalized_host not in LOOPBACK_HOSTS:
        raise WebAuthConfigError(
            "--insecure-dev is restricted to loopback hosts (127.0.0.1, localhost, ::1)."
        )
    return None


def _is_ascii_digits(value: str) -> bool:
    return bool(value) and value.isascii() and value.isdigit()


def _to_jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _to_jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]
    return value


def _serialize_task(task: TaskRecord) -> dict[str, Any]:
    payload = dict(_to_jsonable(task))
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    payload["verification_evidence"] = (
        verification_evidence_to_dict(evidence) if evidence is not None else None
    )
    if task.pending_decision_json:
        try:
            payload["pending_decision"] = _to_jsonable(
                deserialize_human_decision(task.pending_decision_json)
            )
        except ValueError:
            payload["pending_decision"] = None
    else:
        payload["pending_decision"] = None
    return payload


def _serialize_session(
    session: DiscoverySessionRecord,
    *,
    store: Any | None = None,
    item_kinds: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    payload = dict(_to_jsonable(session))
    payload["has_contract_draft"] = read_block(session.latest_brief or "")[0] is not None
    if session.latest_brief:
        payload["latest_brief"] = without_block(session.latest_brief)
    kind: str | None = None
    if session.backlog_item_id:
        if item_kinds is not None:
            kind = item_kinds.get(session.backlog_item_id)
        elif store is not None:
            get_item = getattr(store, "get_backlog_item", None)
            if callable(get_item):
                try:
                    kind = get_item(session.backlog_item_id).kind.value
                except LookupError:
                    kind = None
    payload["backlog_item_kind"] = kind
    return payload


def _authorized_repos(ctx: WebAppContext) -> dict[str, Path]:
    return ctx.config.web.repos if ctx.config.web.repos else ctx.config.telegram.repos


def _resolve_repo_alias(ctx: WebAppContext, alias: str) -> Path:
    cleaned = alias.strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid repo alias {alias!r}.",
        )
    repos = _authorized_repos(ctx)
    target = repos.get(cleaned)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Unauthorized or unknown repo alias '{cleaned}'.",
        )
    return target.resolve()


def _apply_runtime_budget(ctx: WebAppContext, config: FactoryConfig) -> FactoryConfig:
    raw = ctx.store.get_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_MAX_ORDER_CALLS)
    if raw is None:
        return config
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return config
    if type(parsed) is not int or parsed < 1:
        return config
    return replace(config, budget=replace(config.budget, max_order_calls=parsed))


def _resolve_repo_config(ctx: WebAppContext, repo_path: Path | None) -> FactoryConfig:
    if repo_path is None or not repo_path.is_dir():
        return _apply_runtime_budget(ctx, ctx.config)
    try:
        loaded = ctx.config_loader.load(
            repo_path=repo_path,
            global_config_path=ctx.global_config_path,
        )
    except (ConfigLoadError, InvalidPipelineConfigError):
        return _apply_runtime_budget(ctx, ctx.config)
    resolved = replace(
        loaded,
        db_path=ctx.config.db_path,
        artifacts=ctx.config.artifacts,
        web=ctx.config.web,
        presets=loaded.presets or ctx.config.presets,
        model_catalog=loaded.model_catalog or ctx.config.model_catalog,
    )
    return _apply_runtime_budget(ctx, resolved)


DEFAULT_MAX_CALLS_PER_TASK = 10


def _budget_settings(ctx: WebAppContext, repo_path: Path | None) -> dict[str, int]:
    config = _resolve_repo_config(ctx, repo_path)
    value = config.budget.max_order_calls or DEFAULT_MAX_CALLS_PER_TASK
    raw = ctx.store.get_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_MAX_ORDER_CALLS)
    if raw is not None:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if type(parsed) is int and parsed > 0:
            value = parsed
    return {
        "max_order_calls": value,
        "default_max_order_calls": DEFAULT_MAX_CALLS_PER_TASK,
    }


def _workflow_metadata(ctx: WebAppContext, repo: Path | None) -> dict[str, Any]:
    """Describe the same repository profiles and overrides used at enqueue time."""
    config = _resolve_repo_config(ctx, repo)
    global_wf_dir = (
        ctx.global_config_path.parent / "workflows" if ctx.global_config_path else None
    )
    workflows_list: list[dict[str, Any]] = []
    legacy_workflows = {}
    try:
        profiles = ctx.workflow_loader.list_workflows(
            repo_path=repo if repo and repo.is_dir() else None,
            workflows_dir=config.workflows_dir,
            global_workflows_dir=global_wf_dir,
        )
        for profile in profiles:
            if profile.name == config.workflow and config.stages:
                profile = replace(profile, stages=config.stages)
            workflows_list.append(_to_jsonable(profile))
    except (WorkflowLoadError, OSError):
        workflows_list = [{
            "name": config.workflow, "description": "", "source": "config",
            "stages": _to_jsonable(config.stages),
        }]

    # Hidden aliases can differ from a custom odd.yaml or from the active stage overrides.
    for alias in ("compass-odd", "odd-no-rdd"):
        if any(w["name"] == alias for w in workflows_list):
            continue
        try:
            legacy = ctx.workflow_loader.load(alias)
        except (WorkflowLoadError, OSError):
            continue
        if config.workflow == alias:
            legacy = replace(legacy, stages=config.stages)
        legacy_workflows[alias] = _to_jsonable(legacy)
    return {
        "workflows": workflows_list,
        "legacy_workflows": legacy_workflows,
        "default_workflow": config.workflow,
    }


def _convert_role_overrides(
    raw_overrides: dict[str, _RoleOverrideBody] | None,
) -> dict[str, RoleRoutingConfig] | None:
    if not raw_overrides:
        return None
    converted: dict[str, RoleRoutingConfig] = {}
    for role, item in raw_overrides.items():
        cleaned_role = role.strip()
        if not cleaned_role:
            raise ValueError("Role override key must not be empty.")
        converted[cleaned_role] = RoleRoutingConfig(
            runner=item.runner.strip(),
            model=item.model.strip(),
        )
    return converted


def _read_task_diff(ctx: WebAppContext, task: TaskRecord) -> tuple[str, str] | None:
    try:
        diff_path = ctx.artifact_store.resolve_artifact_path(task.task_id, "diff.patch")
        content = diff_path.read_text(encoding="utf-8", errors="replace")
        if content.strip():
            return content, "artifact_store"
    except (ArtifactNotFoundError, ArtifactSecurityError, OSError):
        pass

    if task.worktree_path:
        wt_path = Path(task.worktree_path)
        if wt_path.is_dir():
            capture_fn = getattr(ctx.worktree_manager, "capture_unified_diff", None)
            if callable(capture_fn):
                try:
                    content = capture_fn(
                        wt_path,
                        max_bytes=ctx.config.artifacts.max_diff_bytes,
                    )
                    if content and content.strip():
                        return content, "worktree"
                except Exception:
                    pass
    return None


def _parse_single_byte_range(range_header: str, total_size: int) -> tuple[int, int] | None:
    """Parse RFC 9110 single byte-range header; return (start, end) or None if invalid/416."""
    stripped = range_header.strip()
    if not stripped.lower().startswith("bytes="):
        return None
    spec = stripped[6:].strip()
    if not spec or "," in spec or "-" not in spec or total_size <= 0:
        return None

    start_part, end_part = spec.split("-", 1)
    start_part = start_part.strip()
    end_part = end_part.strip()

    if not start_part and not end_part:
        return None

    if not start_part:
        if not _is_ascii_digits(end_part):
            return None
        suffix = int(end_part)
        if suffix <= 0:
            return None
        start = max(0, total_size - suffix)
        return start, total_size - 1

    if not _is_ascii_digits(start_part):
        return None
    start = int(start_part)
    if start >= total_size:
        return None

    if not end_part:
        return start, total_size - 1

    if not _is_ascii_digits(end_part):
        return None
    end = int(end_part)
    if end < start:
        return None
    return start, min(end, total_size - 1)


def _verified_slice(
    path: Path, start: int, end: int, size: int, expected: str | None,
) -> tuple[BinaryIO, str]:
    """Hash the whole file while retaining only the requested bytes, spilling video to disk."""
    output = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
    digest = hashlib.sha256()
    offset = 0
    try:
        with path.open("rb") as source:
            while chunk := source.read(ARTIFACT_CHUNK_BYTES):
                if offset + len(chunk) > size:
                    raise HTTPException(409, "Evidence changed during download.")
                digest.update(chunk)
                if offset <= end and offset + len(chunk) > start:
                    output.write(chunk[max(0, start - offset):end + 1 - offset])
                offset += len(chunk)
        actual = digest.hexdigest()
        if offset != size or (expected is not None and actual != expected):
            raise HTTPException(409, "Evidence does not match the receipt.")
        output.seek(0)
        return output, actual
    except BaseException:
        output.close()
        raise


def _iter_file_chunks(stream: BinaryIO) -> Iterator[bytes]:
    with stream:
        while chunk := stream.read(ARTIFACT_CHUNK_BYTES):
            yield chunk


def _guess_mime_type(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext in _EXPLICIT_MIME_TYPES:
        return _EXPLICIT_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(file_path.name)
    return guessed or "application/octet-stream"


def _parse_ascii_int(raw_value: str | None) -> int:
    if raw_value is None:
        return 0
    cleaned = raw_value.strip()
    if _is_ascii_digits(cleaned):
        return int(cleaned)
    return 0


def _read_complete_jsonl_events(
    events_path: Path,
    byte_offset: int,
    line_index: int,
) -> tuple[list[tuple[int, dict[str, Any]]], int, int]:
    """Read complete newline-terminated JSON object lines with truncation recovery."""
    try:
        file_size = events_path.stat().st_size
    except OSError:
        return [], 0, 0

    if byte_offset < 0 or file_size < byte_offset:
        byte_offset = 0
        line_index = 0

    results: list[tuple[int, dict[str, Any]]] = []
    try:
        with events_path.open("rb") as handle:
            handle.seek(byte_offset)
            while True:
                raw_line = handle.readline()
                if not raw_line:
                    break
                if not raw_line.endswith(b"\n"):
                    break
                byte_offset += len(raw_line)
                decoded = raw_line.decode("utf-8", errors="replace").strip()
                if not decoded:
                    continue
                try:
                    parsed = json.loads(decoded)
                except ValueError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                line_index += 1
                results.append((line_index, parsed))
    except OSError:
        return [], 0, 0
    return results, byte_offset, line_index


def _read_live_logs_step(
    sink: LiveLogSinkPort,
    task_id: str,
    byte_offset: int,
    since_seq: int,
) -> tuple[tuple[LiveLogEntry, ...], int]:
    """Read live log entries incrementally when supported by the sink."""
    inc_fn = getattr(sink, "read_lines_incremental", None)
    if callable(inc_fn):
        return inc_fn(task_id, byte_offset=byte_offset, since_seq=since_seq, limit=200)
    entries = sink.read_lines(task_id, since_seq=since_seq, limit=200)
    return entries, byte_offset


def _format_sse(
    *,
    event_name: str,
    data_obj: dict[str, Any],
    event_id: str | None = None,
) -> str:
    safe_event = event_name.replace("\r", "").replace("\n", "") or "message"
    lines: list[str] = []
    if event_id is not None:
        safe_id = event_id.replace("\r", "").replace("\n", "")
        lines.append(f"id: {safe_id}")
    lines.append(f"event: {safe_event}")
    lines.append(f"data: {json.dumps(data_obj, ensure_ascii=False)}")
    return "\n".join(lines) + "\n\n"


def _parse_task_stream_cursor(
    *,
    since_event: int,
    since_log: int,
    last_event_id: str | None,
) -> tuple[int, int]:
    resume_evt = since_event
    resume_log = since_log
    if not last_event_id:
        return resume_evt, resume_log

    cleaned = last_event_id.strip()
    if "|" in cleaned:
        for part in cleaned.split("|"):
            if part.startswith("evt:") and _is_ascii_digits(part[4:]):
                resume_evt = max(resume_evt, int(part[4:]))
            elif part.startswith("log:") and _is_ascii_digits(part[4:]):
                resume_log = max(resume_log, int(part[4:]))
        return resume_evt, resume_log

    if cleaned.startswith(("evt-", "evt:")) and _is_ascii_digits(cleaned[4:]):
        resume_evt = max(resume_evt, int(cleaned[4:]))
    elif cleaned.startswith(("log-", "log:")) and _is_ascii_digits(cleaned[4:]):
        resume_log = max(resume_log, int(cleaned[4:]))
    elif _is_ascii_digits(cleaned):
        resume_evt = max(resume_evt, int(cleaned))
    return resume_evt, resume_log


def _map_domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, (UnknownRoleError, UnknownRunnerError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, MergeAuthorizationError):
        return HTTPException(status_code=exc.status_code, detail=str(exc))
    if isinstance(exc, (ArtifactSecurityError, LiveLogSecurityError)):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (ArtifactNotFoundError, LookupError, FileNotFoundError)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (InvalidStateTransitionError, RetryIntegrityError, BudgetStop)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, PrDeliveryError):
        if exc.status_code in {status.HTTP_403_FORBIDDEN, status.HTTP_409_CONFLICT}:
            return HTTPException(status_code=exc.status_code, detail=str(exc))
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    if isinstance(exc, (ValueError, WorktreeError, WorkflowLoadError, ConfigLoadError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


def _source_stale(
    ctx: WebAppContext, task: TaskRecord, receipt: VerificationEvidence
) -> bool:
    if receipt.evidence_stale:
        return True
    if not receipt.candidate_digest:
        return False  # Historical receipt.
    workspace = Path(task.worktree_path) if task.worktree_path else None
    if workspace is None or not workspace.is_dir():
        return task.status != TaskStatus.COMPLETED
    try:
        return ctx.worktree_manager.candidate_digest(workspace) != receipt.candidate_digest
    except (OSError, WorktreeError, UnicodeError):
        return True


def _matches_attempt(art: EvidenceArtifact, receipt: VerificationEvidence) -> bool:
    if receipt.candidate_digest is None:
        return art.sha256 is None  # Legacy, always shown as historical.
    return bool(
        art.sha256 and art.stage_id == receipt.stage_id
        and art.attempt is not None and art.attempt == receipt.attempt
    )


def _receipt_files(
    ctx: WebAppContext,
    task: TaskRecord,
    *,
    receipt: VerificationEvidence | None = None,
    receipt_loaded: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    if not receipt_loaded:
        receipt = deserialize_verification_evidence(task.verification_evidence_json)
    stale = bool(receipt and _source_stale(ctx, task, receipt))
    try:
        stored = {a.path: a for a in ctx.artifact_store.list_artifacts(task.task_id)}
    except ArtifactSecurityError:
        return [], True
    items = []
    for art in receipt.artifacts if receipt else ():
        if art.kind == "diff":
            continue
        if art.path not in stored or not _matches_attempt(art, receipt):
            stale = True
            break
        if art.sha256:
            try:
                path = ctx.artifact_store.resolve_artifact_path(task.task_id, art.path)
                if cached_digest(path, path.stat()).hex() != art.sha256:
                    stale = True
                    break
            except (OSError, ArtifactNotFoundError, ArtifactSecurityError):
                stale = True
                break
        items.append(art)
    if stale:
        items.clear()
    if "diff.patch" in stored:
        items.append(stored["diff.patch"])
    result = []
    for item in items:
        url = f"/api/tasks/{task.task_id}/artifacts/{item.path}"
        if item.sha256:
            url += f"?v={item.sha256}"
        result.append({**_to_jsonable(item), "url": url})
    return result, stale


_CHECK_FAILURE_STAGES = frozenset({"check", "verify"})
_CHECK_FAILURE_STATUSES = frozenset({"failure", "failed"})


def _step_failure_cause(step: StepRunRecord) -> str | None:
    if step.stage_id not in _CHECK_FAILURE_STAGES:
        return None
    if step.status not in _CHECK_FAILURE_STATUSES:
        return None
    if step.runner not in CHECK_RUNNERS:
        return None
    if step.exit_code is None or step.exit_code == 0:
        return None
    return failure_cause(step, command=True, audit=False)


def _serialize_step_run(step: Any) -> dict[str, Any]:
    payload = _to_jsonable(step)
    payload.pop("handoff_text", None)
    payload.pop("session_id", None)
    payload["failure_cause"] = _step_failure_cause(step)
    return payload


def _criterion_detail(receipt: VerificationEvidence | None, stale: bool) -> dict | None:
    if receipt is None or receipt.criteria is None:
        return None
    contract = receipt.criteria
    projection = project_criterion_evidence(replace(receipt, evidence_stale=stale))
    rows = []
    results = projection.items if projection else ()
    for criterion, result in zip(contract.criteria, results, strict=True):
        checked = None
        if result.linked:
            if result.scenario_id and receipt.acceptance:
                checked = receipt.acceptance.candidate
            elif receipt.checked_digest is None:
                checked = receipt.candidate_digest
            elif is_sha256_digest(receipt.checked_digest):
                checked = receipt.checked_digest
            else:
                result = replace(
                    result,
                    linked=False,
                    state="incoherent",
                    detail="Huella de verificación inválida",
                )
        rows.append(
            {
                "checked_digest": checked,
                "criterion_id": result.criterion_id,
                "criterion": criterion.criterion,
                "essential": criterion.essential,
                "pending_coverage": criterion.pending_coverage,
                "state": result.state,
                "vehicle_raw": result.vehicle_raw,
                "scenario_id": result.scenario_id,
                "test": result.test,
                "detail": result.detail,
                "projects": result.projects if result.linked else (),
            }
        )
    # Invalid vehicles leave an issue instead of a criterion. A warning on a
    # retained criterion (e.g. missing command configuration) is not a rejection.
    retained = {item.id for item in contract.criteria}
    rejected = []
    for issue in contract.validation_issues:
        key, _, reason = issue.partition(": ")
        if (
            key
            and key not in retained
            and reason.startswith(
                (
                    "Missing verification vehicle.",
                    "Unsupported verification vehicle ",
                    "Unknown invariant '",
                    "Malformed invariant identifier in ",
                )
            )
        ):
            rejected.append(key)
    return {
        "rejected_ids": list(dict.fromkeys(rejected)),
        "attempt": receipt.attempt,
        "candidate_digest": receipt.candidate_digest,
        "pending_coverage": contract.pending_coverage,
        "validation_issues": contract.validation_issues,
        "items": sorted(rows, key=lambda row: row["state"] == "pass"),
    }


def _build_task_detail_payload(ctx: WebAppContext, task: TaskRecord) -> dict[str, Any]:
    step_runs = ctx.store.list_step_runs(task.task_id)
    receipt = deserialize_verification_evidence(task.verification_evidence_json)
    artifact_items, stale = _receipt_files(ctx, task, receipt=receipt, receipt_loaded=True)
    serialized = _serialize_task(task)
    approval_summary = approval_summary_to_dict(
        build_approval_summary(
            task.title,
            receipt,
            step_runs,
            evidence_stale=stale,
        )
    )
    retry_diagnostics = None
    if task.status in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
        try:
            repo_cfg = _resolve_repo_config(ctx, Path(task.repo_path) if task.repo_path else None)
            retry_diagnostics = _to_jsonable(
                ctx.orchestrator.diagnose_retry(task.task_id, config=repo_cfg)
            )
        except Exception:
            retry_diagnostics = None
    find_item = getattr(ctx.store, "find_backlog_item_for_task", None)
    repo_cfg = _resolve_repo_config(ctx, Path(task.repo_path) if task.repo_path else None)
    try:
        task_budget = ctx.orchestrator._settings_of(task, repo_cfg).budget
    except Exception:
        task_budget = within_agreement(repo_cfg, load_contract(task.contract_json)).budget
    return {
        "call_budget": balance(ctx.store, task.task_id, task_budget),
        "backlog_item_id": find_item(task) if callable(find_item) else None,
        "task": serialized,
        "step_runs": [_serialize_step_run(s) for s in step_runs],
        "verification_evidence": serialized["verification_evidence"],
        "criterion_evidence": _criterion_detail(receipt, stale),
        "pending_decision": serialized["pending_decision"],
        "artifacts": artifact_items,
        "evidence_stale": stale,
        "retry_diagnostics": retry_diagnostics,
        "order_change": ctx.orchestrator.order_change(task),
        "approval_summary": approval_summary,
        "merge_governance": (
            serialized["verification_evidence"].get("merge_governance")
            if isinstance(serialized.get("verification_evidence"), dict)
            else None
        ),
    }


def _serialize_backlog_item(
    item: BacklogItemRecord,
    *,
    backlog_service: BacklogService,
) -> dict[str, Any]:
    payload = dict(_to_jsonable(item))
    payload["content_rev"] = content_rev(item)
    payload.pop("import_base_title", None)
    payload.pop("import_base_details_md", None)
    payload.pop("import_base_priority", None)
    task_status = backlog_service.get_linked_task_status(item.task_id)
    discovery_status = backlog_service.get_linked_discovery_status(item.discovery_session_id)
    payload["task_status"] = task_status.value if task_status is not None else None
    payload["discovery_status"] = discovery_status.value if discovery_status is not None else None
    return payload


def _build_backlog_detail_payload(
    item: BacklogItemRecord,
    *,
    backlog_service: BacklogService,
    ctx: WebAppContext | None = None,
) -> dict[str, Any]:
    serialized = _serialize_backlog_item(item, backlog_service=backlog_service)
    children: list[dict[str, Any]] = []
    if item.kind == BacklogItemKind.PHASE:
        child_records = backlog_service.list_items(
            parent_id=item.item_id,
            include_archived=True,
        )
        children = [
            _serialize_backlog_item(child, backlog_service=backlog_service)
            for child in child_records
        ]
    linked_task_diagnostics = None
    if item.task_id and serialized.get("task_status") in {
        TaskStatus.FAILED.value,
        TaskStatus.CANCELLED.value,
    }:
        try:
            repo_cfg = (
                _resolve_repo_config(ctx, Path(item.repo_path))
                if ctx is not None and item.repo_path
                else None
            )
            diag = backlog_service.get_linked_task_diagnostics(item.item_id, config=repo_cfg)
            if diag is not None:
                linked_task_diagnostics = _to_jsonable(diag)
                linked_task = ctx.store.get_task(item.task_id) if ctx is not None else None
                if linked_task is not None and isinstance(linked_task_diagnostics, dict):
                    linked_task_diagnostics["workflow_name"] = linked_task.workflow_name
                    linked_task_diagnostics["enable_refuter"] = linked_task.enable_refuter
        except Exception:
            linked_task_diagnostics = None
    return {
        "item": serialized,
        "children": children,
        "linked_task_diagnostics": linked_task_diagnostics,
    }


def _build_hitl_gate(ctx: WebAppContext) -> HitlGate:
    """Build the HITL gate with effective out-of-band notifiers as its sink.

    If no effective out-of-band channel is configured, no sink is wired so
    out-of-band actions fail closed. Delivery goes to each notifier directly so
    one failing sink does not hide the failure when none deliver the code.
    """
    oob_notifiers = resolve_oob_notifiers(ctx.notifier)
    if not oob_notifiers:
        return HitlGate(mode=HitlMode.HYBRID, on_code=None)
    holder: dict[str, HitlGate] = {}

    def on_code(ticket: HitlTicket, code: str) -> None:
        task = ctx.store.get_task(ticket.task_id)
        gate = holder.get("gate")
        event = NotificationEvent(
            event_type="mcp_hitl_code",
            task_id=ticket.task_id,
            repo_path=task.repo_path if task is not None else "",
            title=ticket.summary,
            status=task.status if task is not None else TaskStatus.AWAITING_APPROVAL,
            stage_id=ticket.stage,
            total_cost_usd=task.total_cost_usd if task is not None else 0.0,
            message=(
                f"Confirmation code {code} for {ticket.action} on task {ticket.task_id} "
                f"(stage {ticket.stage}, merge={ticket.merge})."
            ),
            created_at=datetime.now(UTC).isoformat(),
            hitl_code=code,
            hitl_action=ticket.action,
            hitl_merge=ticket.merge,
            hitl_ttl_sec=gate.expires_in_sec(ticket) if gate is not None else None,
        )
        delivered = False
        last_error: Exception | None = None
        for target in oob_notifiers:
            try:
                target.notify(event)
                delivered = True
            except Exception as exc:
                last_error = exc
        if not delivered:
            raise last_error or RuntimeError(
                "No out-of-band notifier delivered the confirmation code."
            )

    gate = HitlGate(mode=HitlMode.HYBRID, on_code=on_code)
    holder["gate"] = gate
    return gate


def create_web_app(
    ctx: WebAppContext,
    *,
    sse_poll_interval_sec: float = 0.25,
    sse_heartbeat_sec: float = 15.0,
    sse_max_events: int | None = None,
) -> FastAPI:
    """Build the fail-closed FastAPI application wrapping Compass Factory ports."""
    validated_token = validate_web_auth_settings(
        host=ctx.config.web.host,
        auth_token=ctx.auth_token,
        insecure_dev=ctx.insecure_dev,
    )
    signer = (
        _SessionCookieSigner(validated_token, ctx.session_ttl_sec)
        if validated_token is not None
        else None
    )
    discovery_guard = _InFlightGuard()
    task_guard = _InFlightGuard()
    backlog_guard = _InFlightGuard()
    backlog_service = ctx.backlog_service or BacklogService(
        store=ctx.store,
        orchestrator=ctx.orchestrator,
        discovery_service=ctx.discovery_service,
        notifier=JsonlFileNotifier(ctx.events_path),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        schedules = Schedules(ctx.chat, chat_state) if ctx.chat else None
        if schedules:
            schedules.start()
        async with mcp_door.running():
            yield
        if schedules:
            await asyncio.to_thread(schedules.stop)

    app = FastAPI(
        title="Compass Control Center API", docs_url=None, redoc_url=None, lifespan=lifespan
    )

    def _verify_credentials(
        authorization: str | None,
        cookie_val: str | None,
    ) -> dict[str, Any]:
        if validated_token is None or signer is None:
            return {"authenticated": True, "mode": "insecure_dev"}

        if authorization:
            scheme, _, token_part = authorization.partition(" ")
            if scheme.lower() == "bearer" and token_part:
                if hmac.compare_digest(token_part.strip(), validated_token):
                    return {"authenticated": True, "mode": "bearer"}
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid bearer token.",
            )

        if cookie_val and signer.verify(cookie_val):
            return {"authenticated": True, "mode": "session"}

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    def _authenticate(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        auth_info = _verify_credentials(
            authorization,
            request.cookies.get(ctx.config.web.cookie_name),
        )
        request.state.auth = auth_info
        return auth_info

    @app.middleware("http")
    async def fail_closed_api_auth_middleware(request: Request, call_next: Any) -> Response:
        path = request.url.path
        is_api_path = path == "/api" or path.startswith("/api/")
        if is_api_path and request.method != "OPTIONS" and path not in _PUBLIC_API_PATHS:
            try:
                auth_info = _verify_credentials(
                    request.headers.get("authorization"),
                    request.cookies.get(ctx.config.web.cookie_name),
                )
                request.state.auth = auth_info
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return await call_next(request)

    if ctx.config.web.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(ctx.config.web.cors_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Last-Event-ID"],
        )

    chat_state = StateSource(
        ctx.store,
        backlog_service,
        ctx.config,
        repos=lambda: _authorized_repos(ctx),
        diagnose=lambda task: ctx.orchestrator.diagnose_retry(
            task.task_id, config=_resolve_repo_config(ctx, Path(task.repo_path))
        ),
        diff=lambda task: (_read_task_diff(ctx, task) or (None,))[0],
    )
    app.include_router(build_state_router(ctx.chat, _authenticate, chat_state))
    app.include_router(
        build_deliver_router(ctx.chat, _authenticate, repos=lambda: _authorized_repos(ctx))
    )
    app.include_router(
        build_cards_router(
            ctx.chat,
            _authenticate,
            backlog_service,
            resolve_repo=lambda alias: _resolve_repo_alias(ctx, alias),
            live_context=lambda item: ctx.discovery_service.live_context(
                item, _resolve_repo_config(ctx, Path(item.repo_path))
            ),
            serialize=lambda item: _serialize_backlog_item(item, backlog_service=backlog_service),
            state=chat_state,
        )
    )
    bot_store = SqliteBotStore(ctx.config.db_path)
    bot_store.initialize()

    def _operator_fail(exc: Exception) -> None:
        mapped = _map_domain_error(exc)
        raise ValueError(str(mapped.detail)) from None

    def _operator_task_detail(task_id: str) -> dict[str, Any]:
        task = ctx.store.get_task(task_id)
        if task is None:
            raise LookupError(f"Task '{task_id}' not found.")
        return _build_task_detail_payload(ctx, task)

    def _operator_task_diff(task_id: str) -> dict[str, Any]:
        task = ctx.store.get_task(task_id)
        if task is None:
            raise LookupError(f"Task '{task_id}' not found.")
        loaded = _read_task_diff(ctx, task)
        if loaded is None:
            raise LookupError(f"No diff available for task '{task_id}'.")
        diff_text, source = loaded
        return {"task_id": task_id, "source": source, "diff": diff_text}

    def _operator_approve_task(
        *,
        task_id: str,
        note: str | None,
        merge: bool,
        approved_by: str,
        expected_revision: str | None,
        expected_pr_url: str | None,
        expected_stage: str,
        expected_risk_level: str | None,
    ) -> dict[str, Any]:
        try:
            with task_guard.acquire_or_conflict(
                task_id, f"Task '{task_id}' already has an operation in flight."
            ):
                current_task, repo_cfg = _require_task_and_cfg(task_id)
                current_detail = _build_task_detail_payload(ctx, current_task)
                current_pending = current_detail.get("pending_decision")
                has_pending_options = (
                    isinstance(current_pending, dict) and bool(current_pending.get("options"))
                )
                current_task_payload = current_detail.get("task") or {}
                current_stage = str(
                    current_task_payload.get("current_stage")
                    or current_task_payload.get("stage")
                    or ""
                )
                current_pr_raw = current_task_payload.get("pr_url")
                current_pr_url = current_pr_raw if isinstance(current_pr_raw, str) else None
                if (
                    current_task.status != TaskStatus.AWAITING_APPROVAL
                    or has_pending_options
                    or current_stage != expected_stage
                    or _extract_expected_revision(current_detail) != expected_revision
                    or current_pr_url != expected_pr_url
                    or _extract_risk_level(current_detail) != expected_risk_level
                ):
                    raise ValueError(
                        "Task state changed since prepare_approval; run prepare_approval again."
                    )
                updated = ctx.orchestrator.approve_task(
                    task_id,
                    note=note,
                    config=repo_cfg,
                    merge=merge,
                    approved_by=approved_by,
                    expected_revision=expected_revision,
                    expected_pr_url=expected_pr_url,
                )
                if updated.status == TaskStatus.COMPLETED and hasattr(
                    ctx.store, "list_backlog_items"
                ):
                    backlog_service.sync_task_status(updated.task_id)
                return _build_task_detail_payload(ctx, updated)
        except Exception as exc:
            _operator_fail(exc)
            raise

    def _operator_decide_task(
        task_id: str,
        option: int,
        *,
        expected_stage: str,
        expected_revision: str | None,
        expected_pr_url: str | None,
        expected_risk_level: str | None,
        expected_decision_fingerprint: str | None,
    ) -> dict[str, Any]:
        try:
            with task_guard.acquire_or_conflict(
                task_id, f"Task '{task_id}' already has an operation in flight."
            ):
                current_task, repo_cfg = _require_task_and_cfg(task_id)
                current_detail = _build_task_detail_payload(ctx, current_task)
                current_pending = current_detail.get("pending_decision")
                has_pending_options = (
                    isinstance(current_pending, dict)
                    and isinstance(current_pending.get("options"), list)
                    and bool(current_pending.get("options"))
                )
                current_fingerprint = (
                    _decision_fingerprint(current_pending)
                    if isinstance(current_pending, dict) and has_pending_options
                    else None
                )
                current_task_payload = current_detail.get("task") or {}
                current_stage = str(
                    current_task_payload.get("current_stage")
                    or current_task_payload.get("stage")
                    or ""
                )
                current_pr_raw = current_task_payload.get("pr_url")
                current_pr_url = current_pr_raw if isinstance(current_pr_raw, str) else None
                if (
                    current_task.status != TaskStatus.AWAITING_APPROVAL
                    or current_stage != expected_stage
                    or _extract_expected_revision(current_detail) != expected_revision
                    or current_pr_url != expected_pr_url
                    or _extract_risk_level(current_detail) != expected_risk_level
                    or not has_pending_options
                    or current_fingerprint != expected_decision_fingerprint
                ):
                    raise ValueError(
                        "Pending decision or task state changed since prepare_decision; "
                        "run prepare_decision again."
                    )
                updated = ctx.orchestrator.choose_decision_option(
                    task_id, option, config=repo_cfg
                )
                return _build_task_detail_payload(ctx, updated)
        except Exception as exc:
            _operator_fail(exc)
            raise

    def _operator_feedback_task(
        task_id: str, message: str, target_stage: str | None
    ) -> dict[str, Any]:
        try:
            with task_guard.acquire_or_conflict(
                task_id, f"Task '{task_id}' already has an operation in flight."
            ):
                _, repo_cfg = _require_task_and_cfg(task_id)
                updated = ctx.orchestrator.feedback_task(
                    task_id, message, target_stage=target_stage, config=repo_cfg
                )
                return _build_task_detail_payload(ctx, updated)
        except Exception as exc:
            _operator_fail(exc)
            raise

    def _operator_cancel_task(task_id: str, reason: str | None) -> dict[str, Any]:
        try:
            with task_guard.acquire_or_conflict(
                task_id, f"Task '{task_id}' already has an operation in flight."
            ):
                _, repo_cfg = _require_task_and_cfg(task_id)
                updated = ctx.orchestrator.cancel_task(
                    task_id, reason=reason, config=repo_cfg
                )
                if hasattr(ctx.store, "list_backlog_items"):
                    backlog_service.sync_task_status(updated.task_id)
                return _build_task_detail_payload(ctx, updated)
        except Exception as exc:
            _operator_fail(exc)
            raise

    def _operator_retry_task(
        task_id: str,
        target_stage: str | None,
        note: str | None,
        worktree_recovery: str | None,
    ) -> dict[str, Any]:
        try:
            with task_guard.acquire_or_conflict(
                task_id, f"Task '{task_id}' already has an operation in flight."
            ):
                _, repo_cfg = _require_task_and_cfg(task_id)
                updated = ctx.orchestrator.retry_task(
                    task_id,
                    target_stage=target_stage,
                    note=note,
                    requested_by="mcp:operator",
                    worktree_recovery=worktree_recovery,
                    config=repo_cfg,
                )
                if hasattr(ctx.store, "list_backlog_items"):
                    backlog_service.sync_task_status(updated.task_id)
                return _build_task_detail_payload(ctx, updated)
        except Exception as exc:
            _operator_fail(exc)
            raise

    def _operator_meta() -> dict[str, Any]:
        repos = _authorized_repos(ctx)
        return {
            "repos": [
                {"alias": alias, "path": str(path)} for alias, path in sorted(repos.items())
            ],
            "presets": _to_jsonable(ctx.config.presets),
            "effective_settings": {},
        }

    hitl_gate = ctx.hitl_gate or _build_hitl_gate(ctx)
    bot_desk = BotDesk(
        store=bot_store,
        tasks=ctx.store,
        backlog=backlog_service,
        repos=lambda: _authorized_repos(ctx),
        config_for=lambda path: _resolve_repo_config(ctx, path),
        diagnose=chat_state.diagnose,
        operator=OperatorCallbacks(
            meta=_operator_meta,
            task_detail=_operator_task_detail,
            task_diff=_operator_task_diff,
            approve_task=_operator_approve_task,
            decide_task=_operator_decide_task,
            feedback_task=_operator_feedback_task,
            cancel_task=_operator_cancel_task,
            retry_task=_operator_retry_task,
        ),
        hitl=hitl_gate,
    )
    app.include_router(
        build_bots_router(
            bot_desk,
            _authenticate,
            serialize_item=lambda item: _serialize_backlog_item(
                item, backlog_service=backlog_service
            ),
            http_error=_map_domain_error,
        )
    )
    # Outside /api: it has its own keys, and the one of kband does not open it.
    mcp_door = McpDoor(bot_desk)
    for path in (MCP_PATH, f"{MCP_PATH}/"):
        app.router.routes.append(Route(path, mcp_door, include_in_schema=False))
    # After the routes above: it relays any other known one as it is.
    app.include_router(build_chat_router(ctx.chat, _authenticate))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/auth/login")
    def login(body: _LoginRequest, response: Response) -> dict[str, Any]:
        if validated_token is None or signer is None:
            return {"authenticated": True, "mode": "insecure_dev"}
        if not body.token or not hmac.compare_digest(body.token.strip(), validated_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials.",
            )
        cookie_val = signer.issue()
        response.set_cookie(
            key=ctx.config.web.cookie_name,
            value=cookie_val,
            httponly=True,
            samesite="strict",
            secure=ctx.config.web.cookie_secure,
            max_age=ctx.session_ttl_sec,
            path="/",
        )
        return {"authenticated": True, "mode": "session"}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict[str, bool]:
        if signer is not None:
            signer.revoke(request.cookies.get(ctx.config.web.cookie_name))
        response.delete_cookie(
            key=ctx.config.web.cookie_name,
            path="/",
            httponly=True,
            samesite="strict",
            secure=ctx.config.web.cookie_secure,
        )
        return {"authenticated": False}

    @app.get("/api/auth/me", dependencies=[Depends(_authenticate)])
    def auth_me(request: Request) -> dict[str, Any]:
        return dict(request.state.auth)

    @app.get("/api/meta", dependencies=[Depends(_authenticate)])
    def get_meta() -> dict[str, Any]:
        repos = _authorized_repos(ctx)
        first_repo = next(iter(repos.values()), None)
        defaults = _workflow_metadata(ctx, first_repo)
        # Reuse the default response for repositories with identical profiles.
        repo_workflows = {}
        for alias, repo in repos.items():
            if repo != first_repo and (local := _workflow_metadata(ctx, repo)) != defaults:
                repo_workflows[alias] = local

        eff_preset, eff_roles, sources = describe_effective_roles(
            ctx.config,
            repo_path=first_repo,
            runtime_settings=ctx.store.list_runtime_settings(),
        )
        return {
            "repos": [
                {"alias": alias, "path": str(path)} for alias, path in sorted(repos.items())
            ],
            **defaults,
            "repo_workflows": repo_workflows,
            "presets": _to_jsonable(ctx.config.presets),
            "model_catalog": _to_jsonable(ctx.config.model_catalog),
            "registered_runners": list(ctx.orchestrator.list_registered_runners()),
            "effective_settings": {
                "active_preset": eff_preset,
                "roles": {
                    role: {
                        "runner": routing.runner,
                        "model": routing.model,
                        "source": sources.get(role, "base"),
                    }
                    for role, routing in sorted(eff_roles.items())
                },
            },
            "budget": _budget_settings(ctx, first_repo),
        }

    @app.patch("/api/settings/models", dependencies=[Depends(_authenticate)])
    def patch_model_settings(body: _ModelSettingsPatchBody) -> dict[str, Any]:
        registered_runners = set(ctx.orchestrator.list_registered_runners())
        try:
            clear_preset = body.clear_preset or (
                "active_preset" in body.model_fields_set and body.active_preset is None
            )
            if not clear_preset and body.active_preset is not None:
                if body.active_preset not in ctx.config.presets:
                    available = ", ".join(sorted(ctx.config.presets)) or "(none)"
                    raise ValueError(
                        f"Unknown preset '{body.active_preset}'. Available: {available}"
                    )

            validated_overrides: dict[str, RoleRoutingConfig] | None = None
            if body.role_overrides is not None:
                base_overrides = (
                    {}
                    if body.reset_role_overrides
                    else deserialize_role_overrides(
                        ctx.store.get_runtime_setting(
                            RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES
                        )
                    )
                )
                for role, spec in body.role_overrides.items():
                    cleaned_role = role.strip()
                    if not cleaned_role:
                        raise ValueError("Role name must not be empty.")
                    if spec is None:
                        base_overrides.pop(cleaned_role, None)
                        continue
                    runner_name = spec.runner.strip()
                    model_name = spec.model.strip()
                    if runner_name not in registered_runners:
                        raise ValueError(
                            f"Unknown runner '{runner_name}'. "
                            f"Registered: {', '.join(sorted(registered_runners)) or '(none)'}"
                        )
                    base_overrides[cleaned_role] = RoleRoutingConfig(
                        runner=runner_name,
                        model=model_name,
                    )
                validated_overrides = base_overrides

            # Commit validated mutations only after all checks succeed
            if body.reset_role_overrides:
                ctx.store.delete_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES)
            if clear_preset:
                ctx.store.delete_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET)
            elif body.active_preset is not None:
                ctx.store.set_runtime_setting(
                    RUNTIME_SCOPE_GLOBAL,
                    RUNTIME_KEY_ACTIVE_PRESET,
                    json.dumps(body.active_preset),
                )

            if validated_overrides is not None:
                serialized = serialize_role_overrides(validated_overrides)
                if serialized is None:
                    ctx.store.delete_runtime_setting(
                        RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES
                    )
                else:
                    ctx.store.set_runtime_setting(
                        RUNTIME_SCOPE_GLOBAL,
                        RUNTIME_KEY_ROLE_OVERRIDES,
                        serialized,
                    )

            eff_preset, eff_roles, sources = describe_effective_roles(
                ctx.config,
                runtime_settings=ctx.store.list_runtime_settings(),
            )
        except Exception as exc:
            raise _map_domain_error(exc) from exc

        return {
            "active_preset": eff_preset,
            "roles": {
                role: {
                    "runner": routing.runner,
                    "model": routing.model,
                    "source": sources.get(role, "base"),
                }
                for role, routing in sorted(eff_roles.items())
            },
        }

    @app.patch("/api/settings/budget", dependencies=[Depends(_authenticate)])
    def patch_budget_settings(body: _BudgetSettingsPatchBody) -> dict[str, Any]:
        try:
            ctx.store.set_runtime_setting(
                RUNTIME_SCOPE_GLOBAL,
                RUNTIME_KEY_MAX_ORDER_CALLS,
                json.dumps(body.max_order_calls),
            )
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return _budget_settings(ctx, None)

    @app.get("/api/metrics", dependencies=[Depends(_authenticate)])
    def get_metrics(
        repo: str | None = Query(default=None),
        workflow: str | None = Query(default=None),
    ) -> dict[str, Any]:
        resolved_repo = str(_resolve_repo_alias(ctx, repo)) if repo is not None else None
        metrics = ctx.store.get_workflow_metrics(
            repo_path=resolved_repo,
            workflow_name=workflow,
        )
        return {"metrics": [_to_jsonable(m) for m in metrics]}

    @app.get("/api/tasks", dependencies=[Depends(_authenticate)])
    def list_tasks(
        status_filter: str | None = Query(default=None, alias="status"),
        repo: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        parsed_status: TaskStatus | None = None
        if status_filter is not None and status_filter.strip():
            try:
                parsed_status = TaskStatus(status_filter.strip().upper())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid status filter '{status_filter}'.",
                ) from exc

        resolved_repo = str(_resolve_repo_alias(ctx, repo)) if repo is not None else None
        tasks = ctx.store.list_tasks(status=parsed_status)
        if resolved_repo is not None:
            tasks = [t for t in tasks if str(Path(t.repo_path).resolve()) == resolved_repo]
        tasks.sort(key=lambda t: t.updated_at, reverse=True)
        return {"tasks": [_serialize_task(t) for t in tasks[:limit]]}

    @app.post(
        "/api/tasks",
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(_authenticate)],
    )
    def create_task(body: _CreateTaskBody) -> dict[str, Any]:
        repo_path = _resolve_repo_alias(ctx, body.repo_alias)
        repo_cfg = _resolve_repo_config(ctx, repo_path)
        try:
            overrides = _convert_role_overrides(body.role_overrides)
            task = ctx.orchestrator.enqueue_task(
                repo_path=repo_path,
                title=body.title,
                config=repo_cfg,
                context_brief=body.context_brief,
                pause_after_spec=body.pause_after_spec,
                depends_on_task_id=body.depends_on_task_id,
                workflow_name=body.workflow_name,
                model_preset=body.model_preset,
                role_overrides=overrides,
                enable_refuter=body.enable_refuter,
            )
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return _build_task_detail_payload(ctx, task)

    @app.get("/api/tasks/{task_id}", dependencies=[Depends(_authenticate)])
    def get_task(task_id: str) -> dict[str, Any]:
        task = ctx.store.get_task(task_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task '{task_id}' not found.",
            )
        return _build_task_detail_payload(ctx, task)

    @app.get(
        "/api/tasks/{task_id}/steps/{step_id}/output",
        dependencies=[Depends(_authenticate)],
    )
    def get_task_step_output(task_id: str, step_id: int) -> dict[str, Any]:
        task = ctx.store.get_task(task_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task '{task_id}' not found.",
            )
        output = ctx.store.get_step_run_output(task_id, step_id)
        if output is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No full output available for step '{step_id}'.",
            )
        return {
            "step_id": output.step_id,
            "stage_id": output.stage_id,
            "output": output.output,
            "char_count": output.char_count,
        }

    @app.get("/api/tasks/{task_id}/diff", dependencies=[Depends(_authenticate)])
    def get_task_diff(task_id: str) -> dict[str, Any]:
        task = ctx.store.get_task(task_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task '{task_id}' not found.",
            )
        loaded = _read_task_diff(ctx, task)
        if loaded is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No diff available for task '{task_id}'.",
            )
        diff_text, source = loaded
        return {"task_id": task_id, "source": source, "diff": diff_text}

    def _require_task_and_cfg(task_id: str) -> tuple[TaskRecord, FactoryConfig]:
        task = ctx.store.get_task(task_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task '{task_id}' not found.",
            )
        repo_cfg = _resolve_repo_config(ctx, Path(task.repo_path) if task.repo_path else None)
        return task, repo_cfg

    @app.post("/api/tasks/{task_id}/approve", dependencies=[Depends(_authenticate)])
    def approve_task(task_id: str, body: _ApproveBody) -> dict[str, Any]:
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _, repo_cfg = _require_task_and_cfg(task_id)
            try:
                updated = ctx.orchestrator.approve_task(
                    task_id,
                    note=body.note,
                    config=repo_cfg,
                    merge=body.merge,
                    approved_by="web:operator",
                    expected_revision=body.expected_revision,
                    expected_pr_url=body.expected_pr_url,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            if updated.status == TaskStatus.COMPLETED and hasattr(ctx.store, "list_backlog_items"):
                backlog_service.sync_task_status(updated.task_id)
            return _build_task_detail_payload(ctx, updated)

    @app.post("/api/tasks/{task_id}/decide", dependencies=[Depends(_authenticate)])
    def decide_task(task_id: str, body: _DecideBody) -> dict[str, Any]:
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _, repo_cfg = _require_task_and_cfg(task_id)
            try:
                updated = ctx.orchestrator.choose_decision_option(
                    task_id, body.option, config=repo_cfg
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return _build_task_detail_payload(ctx, updated)

    @app.post("/api/tasks/{task_id}/feedback", dependencies=[Depends(_authenticate)])
    def feedback_task(task_id: str, body: _FeedbackBody) -> dict[str, Any]:
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _, repo_cfg = _require_task_and_cfg(task_id)
            try:
                updated = ctx.orchestrator.feedback_task(
                    task_id,
                    body.message,
                    target_stage=body.target_stage,
                    config=repo_cfg,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return _build_task_detail_payload(ctx, updated)

    @app.post("/api/tasks/{task_id}/cancel", dependencies=[Depends(_authenticate)])
    def cancel_task(task_id: str, body: _CancelBody) -> dict[str, Any]:
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _, repo_cfg = _require_task_and_cfg(task_id)
            try:
                updated = ctx.orchestrator.cancel_task(
                    task_id, reason=body.reason, config=repo_cfg
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            if hasattr(ctx.store, "list_backlog_items"):
                backlog_service.sync_task_status(updated.task_id)
            return _build_task_detail_payload(ctx, updated)

    @app.get("/api/tasks/{task_id}/retry-plan", dependencies=[Depends(_authenticate)])
    def get_task_retry_plan(task_id: str) -> dict[str, Any]:
        _, repo_cfg = _require_task_and_cfg(task_id)
        try:
            diag = ctx.orchestrator.diagnose_retry(task_id, config=repo_cfg)
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return _to_jsonable(diag)

    @app.post("/api/tasks/{task_id}/retry", dependencies=[Depends(_authenticate)])
    def retry_task(task_id: str, body: _RetryBody | None = None) -> dict[str, Any]:
        payload = body or _RetryBody()
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _, repo_cfg = _require_task_and_cfg(task_id)
            try:
                overrides = _convert_role_overrides(payload.role_overrides)
                updated = ctx.orchestrator.retry_task(
                    task_id,
                    target_stage=payload.target_stage,
                    note=payload.note,
                    requested_by=payload.requested_by or "web:operator",
                    role_overrides=overrides,
                    worktree_recovery=payload.worktree_recovery,
                    config=repo_cfg,
                    pause_id=payload.pause_id,
                    max_corrections=payload.max_corrections,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            if hasattr(ctx.store, "list_backlog_items"):
                backlog_service.sync_task_status(updated.task_id)
            return _build_task_detail_payload(ctx, updated)

    @app.post("/api/tasks/{task_id}/continue", dependencies=[Depends(_authenticate)])
    def continue_task(task_id: str, body: _ContinueBody | None = None) -> dict[str, Any]:
        payload = body or _ContinueBody()
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _, repo_cfg = _require_task_and_cfg(task_id)
            try:
                updated = ctx.orchestrator.retry_task(
                    task_id,
                    note=payload.note,
                    requested_by=payload.requested_by or "web:operator",
                    config=repo_cfg,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            if hasattr(ctx.store, "list_backlog_items"):
                backlog_service.sync_task_status(updated.task_id)
            return _build_task_detail_payload(ctx, updated)

    @app.post("/api/tasks/{task_id}/park", dependencies=[Depends(_authenticate)])
    def park_task(task_id: str, body: _ParkBody | None = None) -> dict[str, Any]:
        payload = body or _ParkBody()
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _require_task_and_cfg(task_id)
            try:
                updated = ctx.orchestrator.park_task(
                    task_id,
                    reason=payload.reason,
                    requested_by=payload.requested_by or "web",
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return _build_task_detail_payload(ctx, updated)

    @app.post("/api/tasks/{task_id}/resolve", dependencies=[Depends(_authenticate)])
    def resolve_task(task_id: str, body: _ResolveBody) -> dict[str, Any]:
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            _, repo_cfg = _require_task_and_cfg(task_id)
            try:
                updated = ctx.orchestrator.resolve_task_manually(
                    task_id,
                    commit_ref=body.commit_ref,
                    note=body.note,
                    pr_url=body.pr_url,
                    prune_worktree=body.prune_worktree,
                    requested_by=body.requested_by or "web",
                    config=repo_cfg,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            if updated.status == TaskStatus.COMPLETED and hasattr(ctx.store, "list_backlog_items"):
                backlog_service.sync_task_status(updated.task_id)
            return _build_task_detail_payload(ctx, updated)

    @app.post("/api/tasks/{task_id}/ask", dependencies=[Depends(_authenticate)])
    def ask_task(task_id: str, body: _AskBody) -> dict[str, Any]:
        with task_guard.acquire_or_conflict(
            task_id, f"Task '{task_id}' already has an operation in flight."
        ):
            task, repo_cfg = _require_task_and_cfg(task_id)
            if task.status in {TaskStatus.RUNNING, TaskStatus.QUEUED}:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Cannot run read-only Q&A while task '{task_id}' is "
                        f"{task.status.value}."
                    ),
                )
            step_runs = ctx.store.list_step_runs(task_id)
            evidence = deserialize_verification_evidence(task.verification_evidence_json)
            diff_loaded = _read_task_diff(ctx, task)
            diff_text = diff_loaded[0] if diff_loaded is not None else None
            try:
                answer = ctx.discovery_service.ask_task_question(
                    task,
                    body.question,
                    config=repo_cfg,
                    step_runs=step_runs,
                    diff_text=diff_text,
                    evidence=evidence,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return _to_jsonable(answer)

    @app.get("/api/tasks/{task_id}/artifacts", dependencies=[Depends(_authenticate)])
    def list_task_artifacts(task_id: str) -> dict[str, Any]:
        task, _ = _require_task_and_cfg(task_id)
        items, stale = _receipt_files(ctx, task)
        return {"task_id": task_id, "artifacts": items, "evidence_stale": stale}

    @app.get(
        "/api/tasks/{task_id}/artifacts/{artifact_path:path}",
        dependencies=[Depends(_authenticate)],
    )
    def serve_task_artifact(
        task_id: str,
        artifact_path: str,
        v: str | None = None,
        range_header: str | None = Header(default=None, alias="Range"),
        if_none_match: str | None = Header(default=None, alias="If-None-Match"),
    ) -> Response:
        task, _ = _require_task_and_cfg(task_id)
        try:
            path = ctx.artifact_store.resolve_artifact_path(task_id, artifact_path)
            size = path.stat().st_size
        except Exception as exc:
            raise _map_domain_error(exc) from exc

        expected = None
        if artifact_path != "diff.patch":
            receipt = deserialize_verification_evidence(task.verification_evidence_json)
            if not receipt:
                raise HTTPException(404, "No evidence receipt.")
            art = next((a for a in receipt.artifacts if a.path == artifact_path), None)
            if not art:
                raise HTTPException(404, "Artifact is not part of this receipt.")
            if _source_stale(ctx, task, receipt) or not _matches_attempt(art, receipt):
                raise HTTPException(409, "Stale evidence.")
            expected = art.sha256
            if expected and art.size_bytes is not None and art.size_bytes != size:
                raise HTTPException(409, "Evidence size changed.")
        if v is not None and v != expected:
            raise HTTPException(409, "Evidence version changed.")

        start, end = 0, size - 1
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-cache"}
        if range_header is not None:
            parsed = _parse_single_byte_range(range_header, size)
            if parsed is None:
                headers["Content-Range"] = f"bytes */{size}"
                return Response(status_code=416, headers=headers)
            start, end = parsed
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"

        stream, digest = _verified_slice(path, start, end, size, expected)
        headers["ETag"] = f'"{digest}"'
        if if_none_match == headers["ETag"] and range_header is None:
            stream.close()
            return Response(status_code=304, headers=headers)
        headers["Content-Length"] = str(end - start + 1)
        return StreamingResponse(
            _iter_file_chunks(stream),
            status_code=206 if range_header else 200,
            media_type=_guess_mime_type(path),
            headers=headers,
        )

    @app.get("/api/discovery/sessions", dependencies=[Depends(_authenticate)])
    def list_discovery_sessions(
        status_filter: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        parsed_status: DiscoveryStatus | None = None
        if status_filter is not None and status_filter.strip():
            try:
                parsed_status = DiscoveryStatus(status_filter.strip().upper())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid DiscoveryStatus '{status_filter}'.",
                ) from exc
        sessions = ctx.discovery_service.list_sessions(status=parsed_status, limit=limit)
        item_kinds: dict[str, str] = {}
        if any(s.backlog_item_id for s in sessions):
            list_items = getattr(ctx.store, "list_backlog_items", None)
            if callable(list_items):
                item_kinds = {
                    it.item_id: it.kind.value for it in list_items(include_archived=True)
                }
        return {
            "sessions": [
                _serialize_session(s, item_kinds=item_kinds) for s in sessions
            ]
        }

    @app.post(
        "/api/discovery/sessions",
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(_authenticate)],
    )
    def create_discovery_session(body: _CreateDiscoveryBody) -> dict[str, Any]:
        repo_path = _resolve_repo_alias(ctx, body.repo_alias)
        repo_cfg = _resolve_repo_config(ctx, repo_path)
        try:
            session, reply = ctx.discovery_service.start_session(
                chat_id=body.chat_id,
                repo_alias=body.repo_alias.strip(),
                repo_path=repo_path,
                initial_idea=body.initial_idea,
                config=repo_cfg,
                allow_multiple_active=True,
            )
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return {
            "session": _serialize_session(session, store=ctx.store),
            "reply": reply,
        }

    @app.get("/api/discovery/sessions/{session_id}", dependencies=[Depends(_authenticate)])
    def get_discovery_session(session_id: str) -> dict[str, Any]:
        session = ctx.discovery_service.get_session(session_id)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Discovery session '{session_id}' not found.",
            )
        return {"session": _serialize_session(session, store=ctx.store)}

    @app.post(
        "/api/discovery/sessions/{session_id}/messages",
        dependencies=[Depends(_authenticate)],
    )
    def post_discovery_message(session_id: str, body: _DiscoveryMessageBody) -> dict[str, Any]:
        with discovery_guard.acquire_or_conflict(
            session_id,
            f"Discovery session '{session_id}' already has a turn in flight.",
        ):
            existing = ctx.discovery_service.get_session(session_id)
            if existing is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Discovery session '{session_id}' not found.",
                )
            repo_cfg = _resolve_repo_config(ctx, Path(existing.repo_path))
            try:
                updated, reply = ctx.discovery_service.reply_session_by_id(
                    session_id,
                    body.message,
                    repo_cfg,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return {
                "session": _serialize_session(updated, store=ctx.store),
                "reply": reply,
            }

    @app.post(
        "/api/discovery/sessions/{session_id}/confirm",
        dependencies=[Depends(_authenticate)],
    )
    def confirm_discovery_session(
        session_id: str,
        body: _DiscoveryConfirmBody,
    ) -> dict[str, Any]:
        with discovery_guard.acquire_or_conflict(
            session_id,
            f"Discovery session '{session_id}' already has an operation in flight.",
        ):
            existing = ctx.discovery_service.get_session(session_id)
            if existing is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Discovery session '{session_id}' not found.",
                )
            repo_cfg = _resolve_repo_config(ctx, Path(existing.repo_path))
            try:
                overrides = _convert_role_overrides(body.role_overrides)
                completed, task = ctx.discovery_service.confirm_session(
                    session_id=session_id,
                    config=repo_cfg,
                    pause_after_spec=body.pause_after_spec,
                    workflow_name=body.workflow_name,
                    model_preset=body.model_preset,
                    role_overrides=overrides,
                    enable_refuter=body.enable_refuter,
                    agreement=body.contract.agreement() if body.contract else None,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return {
                "session": _serialize_session(completed, store=ctx.store),
                "task": _serialize_task(task),
            }

    @app.post(
        "/api/discovery/sessions/{session_id}/discard",
        dependencies=[Depends(_authenticate)],
    )
    def discard_discovery_session(session_id: str) -> dict[str, Any]:
        with discovery_guard.acquire_or_conflict(
            session_id,
            f"Discovery session '{session_id}' already has an operation in flight.",
        ):
            try:
                discarded = ctx.discovery_service.discard_session(session_id)
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return {"session": _serialize_session(discarded, store=ctx.store)}

    @app.post(
        "/api/discovery/sessions/{session_id}/save-backlog",
        dependencies=[Depends(_authenticate)],
    )
    def save_discovery_to_backlog(
        session_id: str,
        body: _SaveDiscoveryToBacklogBody | None = None,
    ) -> dict[str, Any]:
        payload = body or _SaveDiscoveryToBacklogBody()
        with discovery_guard.acquire_or_conflict(
            session_id,
            f"Discovery session '{session_id}' already has an operation in flight.",
        ):
            try:
                item, session = backlog_service.save_discovery_to_backlog(
                    session_id,
                    title=payload.title,
                    summary=payload.summary,
                    priority=payload.priority,
                    kind=payload.kind,
                    parent_id=payload.parent_id,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return {
                "item": _serialize_backlog_item(item, backlog_service=backlog_service),
                "session": _serialize_session(session, store=ctx.store),
            }

    @app.post(
        "/api/discovery/sessions/{session_id}/apply-split",
        dependencies=[Depends(_authenticate)],
    )
    def apply_discovery_split(
        session_id: str,
        body: _ApplyDiscoverySplitBody | None = None,
    ) -> dict[str, Any]:
        payload = body or _ApplyDiscoverySplitBody()
        with discovery_guard.acquire_or_conflict(
            session_id,
            f"Discovery session '{session_id}' already has an operation in flight.",
        ):
            try:
                proposals = (
                    [
                        BacklogSplitProposal(
                            title=p.title.strip(),
                            summary=p.summary.strip(),
                            details_md=p.details_md,
                            priority=p.priority,
                            criteria=p.criteria,
                            allowed=p.allowed,
                        )
                        for p in payload.proposals
                    ]
                    if payload.proposals is not None
                    else None
                )
                phase, created = backlog_service.apply_discovery_split(
                    session_id,
                    proposals=proposals,
                    phase_item_id=payload.phase_item_id,
                )
                updated_session = ctx.discovery_service.get_session(session_id)
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return {
                "phase": _serialize_backlog_item(phase, backlog_service=backlog_service),
                "items": [
                    _serialize_backlog_item(item, backlog_service=backlog_service)
                    for item in created
                ],
                "session": (
                    _serialize_session(updated_session, store=ctx.store)
                    if updated_session
                    else None
                ),
            }

    @app.get("/api/backlog", dependencies=[Depends(_authenticate)])
    def list_backlog(
        repo: str | None = Query(default=None),
        status_filter: str | None = Query(default=None, alias="status"),
        kind_filter: str | None = Query(default=None, alias="kind"),
        include_archived: bool = Query(default=False),
    ) -> dict[str, Any]:
        repo_alias: str | None = None
        if repo is not None and repo.strip():
            _resolve_repo_alias(ctx, repo)
            repo_alias = repo.strip()

        parsed_status: BacklogItemStatus | None = None
        if status_filter is not None and status_filter.strip():
            try:
                parsed_status = BacklogItemStatus(status_filter.strip().upper())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid BacklogItemStatus '{status_filter}'.",
                ) from exc

        parsed_kind: BacklogItemKind | None = None
        if kind_filter is not None and kind_filter.strip():
            try:
                parsed_kind = BacklogItemKind(kind_filter.strip().lower())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid BacklogItemKind '{kind_filter}'.",
                ) from exc

        items = backlog_service.list_items(
            repo_alias=repo_alias,
            status=parsed_status,
            kind=parsed_kind,
            include_archived=include_archived,
        )
        return {
            "items": [
                _serialize_backlog_item(item, backlog_service=backlog_service)
                for item in items
            ]
        }

    @app.post(
        "/api/backlog",
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(_authenticate)],
    )
    def create_backlog_item(body: _CreateBacklogItemBody) -> dict[str, Any]:
        repo_path = _resolve_repo_alias(ctx, body.repo_alias)
        try:
            created = backlog_service.create_item(
                repo_alias=body.repo_alias.strip(),
                repo_path=repo_path,
                title=body.title,
                kind=body.kind,
                parent_id=body.parent_id,
                summary=body.summary,
                details_md=body.details_md,
                priority=body.priority,
                position=body.position,
            )
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return _build_backlog_detail_payload(created, backlog_service=backlog_service)

    @app.post("/api/backlog/import", dependencies=[Depends(_authenticate)])
    def import_backlog_markdown(body: _ImportBacklogBody) -> dict[str, Any]:
        repo_path = _resolve_repo_alias(ctx, body.repo_alias)
        try:
            report = backlog_service.import_from_markdown(
                body.repo_alias.strip(),
                repo_path,
                file_path=body.file_path,
            )
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        payload = _to_jsonable(report)
        payload["items"] = [
            _serialize_backlog_item(item, backlog_service=backlog_service)
            for item in report.items
        ]
        return payload

    @app.get("/api/backlog/{item_id}", dependencies=[Depends(_authenticate)])
    def get_backlog_item(item_id: str) -> dict[str, Any]:
        try:
            item = backlog_service.get_item(item_id)
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return _build_backlog_detail_payload(item, backlog_service=backlog_service, ctx=ctx)

    @app.patch("/api/backlog/{item_id}", dependencies=[Depends(_authenticate)])
    def update_backlog_item(item_id: str, body: _UpdateBacklogItemBody) -> dict[str, Any]:
        fields = body.model_fields_set
        try:
            updated = backlog_service.update_item(
                item_id,
                title=body.title if "title" in fields and body.title is not None else UNSET,
                summary=body.summary if "summary" in fields and body.summary is not None else UNSET,
                details_md=(
                    body.details_md
                    if "details_md" in fields and body.details_md is not None
                    else UNSET
                ),
                priority=(
                    body.priority if "priority" in fields and body.priority is not None else UNSET
                ),
                status=body.status if "status" in fields and body.status is not None else UNSET,
                kind=body.kind if "kind" in fields and body.kind is not None else UNSET,
                parent_id=body.parent_id if "parent_id" in fields else UNSET,
                position=(
                    body.position if "position" in fields and body.position is not None else UNSET
                ),
            )
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return _build_backlog_detail_payload(updated, backlog_service=backlog_service)

    @app.delete("/api/backlog/{item_id}", dependencies=[Depends(_authenticate)])
    def delete_backlog_item(item_id: str) -> dict[str, Any]:
        try:
            deleted_count = backlog_service.delete_item(item_id)
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        return {"item_id": item_id, "deleted_count": deleted_count}

    @app.post("/api/backlog/{item_id}/discuss", dependencies=[Depends(_authenticate)])
    def discuss_backlog_item(
        item_id: str,
        body: _DiscussBacklogBody | None = None,
    ) -> dict[str, Any]:
        payload = body or _DiscussBacklogBody()
        with backlog_guard.acquire_or_conflict(
            f"discuss:{item_id}",
            f"Backlog item '{item_id}' already has a Discovery request in flight.",
        ):
            try:
                existing = backlog_service.get_item(item_id)
                repo_cfg = _resolve_repo_config(ctx, Path(existing.repo_path))
                updated_item, session, reply = backlog_service.start_discovery_from_item(
                    item_id,
                    config=repo_cfg,
                    chat_id=payload.chat_id,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return {
                "item": _serialize_backlog_item(updated_item, backlog_service=backlog_service),
                "session": _serialize_session(session, store=ctx.store),
                "reply": reply,
            }

    @app.post("/api/contracts/preview", dependencies=[Depends(_authenticate)])
    def preview_contract(body: _ContractPreviewBody) -> dict[str, Any]:
        """Contract that launching now would freeze, with the terms as edited so far."""
        try:
            if body.session_id:
                session = ctx.discovery_service.get_session(body.session_id)
                if session is None:
                    raise LookupError(f"Discovery session '{body.session_id}' not found.")
                cfg = _resolve_repo_config(ctx, Path(session.repo_path))
                draft, source_rev = ctx.discovery_service.preview_contract(session, cfg)
            elif body.item_id:
                item = backlog_service.get_item(body.item_id)
                cfg = _resolve_repo_config(ctx, Path(item.repo_path))
                draft, source_rev = backlog_service.preview_contract(item, cfg)
            else:
                raise ValueError("Indica una ficha o una conversación.")
            if body.terms is not None:
                draft = replace(draft, terms=parse_terms(body.terms))
        except Exception as exc:
            raise _map_domain_error(exc) from exc
        invariants = [s.id for s in active_acceptance_scenarios(cfg.acceptance)]
        return {
            "title": draft.title,
            "terms": dump_terms(draft.terms),
            "digest": draft.digest,
            "source_rev": source_rev,
            "gaps": list(find_gaps(draft.terms, invariants)),
            "errors": list(find_errors(draft.terms, invariants)),
            "notes": list(draft.notes),
            "max_calls": draft.max_calls,
            "delivery": draft.delivery,
            # A policy of the project. Confirming a contract neither turns it on nor replaces it.
            "automatic_merge": draft.automatic_merge,
        }

    @app.post("/api/backlog/{item_id}/launch", dependencies=[Depends(_authenticate)])
    def launch_backlog_item(
        item_id: str,
        body: _LaunchBacklogBody | None = None,
    ) -> dict[str, Any]:
        payload = body or _LaunchBacklogBody()
        with backlog_guard.acquire_or_conflict(
            f"launch:{item_id}",
            f"Backlog item '{item_id}' already has a launch request in flight.",
        ):
            try:
                existing = backlog_service.get_item(item_id)
                repo_cfg = _resolve_repo_config(ctx, Path(existing.repo_path))
                overrides = _convert_role_overrides(payload.role_overrides)
                updated_item, task = backlog_service.launch_item(
                    item_id,
                    config=repo_cfg,
                    workflow_name=payload.workflow_name,
                    model_preset=payload.model_preset,
                    role_overrides=overrides,
                    pause_after_spec=payload.pause_after_spec,
                    depends_on_task_id=payload.depends_on_task_id,
                    enable_refuter=payload.enable_refuter,
                    agreement=payload.contract.agreement() if payload.contract else None,
                )
            except Exception as exc:
                raise _map_domain_error(exc) from exc
            return {
                "item": _serialize_backlog_item(updated_item, backlog_service=backlog_service),
                "task": _serialize_task(task),
            }

    @app.get("/api/events", dependencies=[Depends(_authenticate)])
    async def stream_global_events(
        request: Request,
        since: int = Query(default=0, ge=0),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        resume_after = max(since, _parse_ascii_int(last_event_id))

        async def _event_generator() -> AsyncIterator[str]:
            byte_offset = 0
            line_index = 0
            emitted = 0
            last_heartbeat = time.monotonic()

            try:
                initial_events, byte_offset, line_index = await asyncio.to_thread(
                    _read_complete_jsonl_events, ctx.events_path, byte_offset, line_index
                )
                if resume_after == 0 and len(initial_events) > DEFAULT_SSE_REPLAY_LIMIT:
                    initial_events = initial_events[-DEFAULT_SSE_REPLAY_LIMIT:]

                for idx, obj in initial_events:
                    if await request.is_disconnected():
                        return
                    if idx <= resume_after:
                        continue
                    yield _format_sse(
                        event_name=str(obj.get("event_type", "message")),
                        data_obj=obj,
                        event_id=str(idx),
                    )
                    emitted += 1
                    last_heartbeat = time.monotonic()
                    if sse_max_events is not None and emitted >= sse_max_events:
                        return

                while True:
                    if await request.is_disconnected():
                        return
                    new_events, byte_offset, line_index = await asyncio.to_thread(
                        _read_complete_jsonl_events, ctx.events_path, byte_offset, line_index
                    )
                    for idx, obj in new_events:
                        if await request.is_disconnected():
                            return
                        if idx <= resume_after:
                            continue
                        yield _format_sse(
                            event_name=str(obj.get("event_type", "message")),
                            data_obj=obj,
                            event_id=str(idx),
                        )
                        emitted += 1
                        last_heartbeat = time.monotonic()
                        if sse_max_events is not None and emitted >= sse_max_events:
                            return

                    now = time.monotonic()
                    if now - last_heartbeat >= sse_heartbeat_sec:
                        yield ": keepalive\n\n"
                        last_heartbeat = now

                    await asyncio.sleep(sse_poll_interval_sec)
            except asyncio.CancelledError:
                return

        return StreamingResponse(
            _event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.get("/api/tasks/{task_id}/stream", dependencies=[Depends(_authenticate)])
    async def stream_task_events(
        task_id: str,
        request: Request,
        since_event: int = Query(default=0, ge=0),
        since_log: int = Query(default=0, ge=0),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        try:
            validate_live_log_task_id(task_id)
        except LiveLogSecurityError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        task = await asyncio.to_thread(ctx.store.get_task, task_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task '{task_id}' not found.",
            )

        resume_evt, resume_log = _parse_task_stream_cursor(
            since_event=since_event,
            since_log=since_log,
            last_event_id=last_event_id,
        )

        async def _task_stream_generator() -> AsyncIterator[str]:
            byte_offset = 0
            line_index = 0
            log_byte_offset = 0
            last_evt_idx = resume_evt
            last_seq = resume_log
            emitted = 0
            last_heartbeat = time.monotonic()

            try:
                while True:
                    if await request.is_disconnected():
                        return

                    events, byte_offset, line_index = await asyncio.to_thread(
                        _read_complete_jsonl_events, ctx.events_path, byte_offset, line_index
                    )
                    for idx, obj in events:
                        if await request.is_disconnected():
                            return
                        if idx <= resume_evt:
                            continue
                        if str(obj.get("task_id", "")) != task_id:
                            continue
                        last_evt_idx = max(last_evt_idx, idx)
                        yield _format_sse(
                            event_name=str(obj.get("event_type", "task_event")),
                            data_obj=obj,
                            event_id=f"evt:{last_evt_idx}|log:{last_seq}",
                        )
                        emitted += 1
                        last_heartbeat = time.monotonic()
                        if sse_max_events is not None and emitted >= sse_max_events:
                            return

                    log_entries, log_byte_offset = await asyncio.to_thread(
                        _read_live_logs_step,
                        ctx.live_log_sink,
                        task_id,
                        log_byte_offset,
                        last_seq,
                    )
                    for entry in log_entries:
                        if await request.is_disconnected():
                            return
                        last_seq = max(last_seq, entry.seq)
                        yield _format_sse(
                            event_name="live_log",
                            data_obj=_to_jsonable(entry),
                            event_id=f"evt:{last_evt_idx}|log:{last_seq}",
                        )
                        emitted += 1
                        last_heartbeat = time.monotonic()
                        if sse_max_events is not None and emitted >= sse_max_events:
                            return

                    now = time.monotonic()
                    if now - last_heartbeat >= sse_heartbeat_sec:
                        yield ": keepalive\n\n"
                        last_heartbeat = now

                    await asyncio.sleep(sse_poll_interval_sec)
            except asyncio.CancelledError:
                return

        return StreamingResponse(
            _task_stream_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    static_dir = ctx.config.web.static_dir
    if static_dir is not None:
        resolved_static = static_dir.resolve()
        index_html = resolved_static / "index.html"
        if index_html.is_file():
            assets_dir = resolved_static / "assets"
            if assets_dir.is_dir():
                app.mount("/assets", StaticFiles(directory=assets_dir), name="spa_assets")

            # Their names do not change with each version: without this a phone may keep the old
            # ones, also `sw.js`, for as long as it likes.
            revalidate = {"Cache-Control": "no-cache"}

            @app.exception_handler(StarletteHTTPException)
            async def spa_http_exception_handler(
                request: Request,
                exc: StarletteHTTPException,
            ) -> Response:
                req_path = request.url.path
                is_api_path = req_path == "/api" or req_path.startswith("/api/")
                if (
                    exc.status_code == status.HTTP_404_NOT_FOUND
                    and not is_api_path
                    and request.method in {"GET", "HEAD"}
                ):
                    decoded_path = unquote(req_path)
                    if "\x00" in req_path or "\x00" in decoded_path:
                        return JSONResponse(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            content={"detail": "Invalid static path."},
                        )
                    rel = req_path.lstrip("/")
                    decoded_rel = decoded_path.lstrip("/")
                    if rel:
                        if (
                            ".." in Path(rel).parts
                            or "\\" in rel
                            or ".." in Path(decoded_rel).parts
                            or "\\" in decoded_rel
                        ):
                            return JSONResponse(
                                status_code=status.HTTP_403_FORBIDDEN,
                                content={"detail": "Forbidden static path."},
                            )
                        candidate = (resolved_static / rel).resolve()
                        if not candidate.is_relative_to(resolved_static):
                            return JSONResponse(
                                status_code=status.HTTP_403_FORBIDDEN,
                                content={"detail": "Forbidden static path."},
                            )
                        if candidate.is_file():
                            return FileResponse(candidate, headers=revalidate)
                    return FileResponse(index_html, headers=revalidate)
                return await http_exception_handler(request, exc)

    return app
