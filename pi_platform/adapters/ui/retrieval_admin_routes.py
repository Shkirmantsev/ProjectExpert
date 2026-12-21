"""Administrative retrieval HTTP routes (open spec change PR 11, plan §59, §60).

Covers the ``one-command-production-ux`` spec delta: the platform
MUST expose administrative endpoints

* ``GET   /api/v1/admin/retrieval``
* ``PUT   /api/v1/admin/retrieval``
* ``POST  /api/v1/admin/models/pull``
* ``POST  /api/v1/admin/reindex``
* ``GET   /api/v1/admin/jobs/<job_id>``

and MUST require an ``administrator`` capability to invoke them — an
ordinary ``coding-agent`` caller receives HTTP 403 with a structured
``{"error", "code", "details"}`` body.

The module has **no Flask dependency**: it ships a tiny dispatcher
over an explicit route table. ``register_routes(app, ...)`` returns a
``dispatch(method, path, body)`` callable that recognises the
``/api/v1/admin/...`` paths and passes every other path through to
``app`` (which may be a plain ``(method, path, body) -> response``
callable or an object exposing ``add_route(path, method, handler)``).
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from pi_platform.core.control.retrieval_settings import (
    RetrievalSettings,
    RetrievalSettingsError,
    load_retrieval_settings,
    normalise_model_alias,
    save_retrieval_settings,
    validate_retrieval_settings,
)


__all__ = [
    "RouteResponse",
    "RetrievalAdminRoutes",
    "register_routes",
    "create_dispatcher",
    "build_route_table",
    "ADMIN_PREFIX",
    "ADMIN_CAPABILITY",
    "RETRIEVAL_PATH",
    "MODELS_PULL_PATH",
    "REINDEX_PATH",
    "JOBS_PREFIX",
]


ADMIN_CAPABILITY = "administrator"
RETRIEVAL_PATH = "/api/v1/admin/retrieval"
MODELS_PULL_PATH = "/api/v1/admin/models/pull"
REINDEX_PATH = "/api/v1/admin/reindex"
SOURCE_ENCODINGS_PATH = "/api/v1/admin/source-encodings"
JOBS_PREFIX = "/api/v1/admin/jobs/"
ADMIN_PREFIX = "/api/v1/admin/"

_FIXED_ADMIN_PATHS = frozenset({
    RETRIEVAL_PATH, MODELS_PULL_PATH, REINDEX_PATH, SOURCE_ENCODINGS_PATH,
})


@dataclass(frozen=True)
class RouteResponse:
    """A JSON-able HTTP response (status code + body)."""

    status: int
    body: dict[str, Any]

    @classmethod
    def ok(cls, body: Mapping[str, Any], *, status: int = 200) -> "RouteResponse":
        return cls(status=status, body=dict(body))

    @classmethod
    def error(
        cls,
        status: int,
        *,
        error: str,
        code: str,
        details: Optional[Mapping[str, Any]] = None,
    ) -> "RouteResponse":
        """The mandated structured error shape."""

        return cls(
            status=status,
            body={
                "error": error,
                "code": code,
                "details": dict(details or {}),
            },
        )

    def json(self) -> str:
        """Serialise the body for the wire."""

        return json.dumps(self.body, sort_keys=True)


def _as_mapping(body: Any) -> Mapping[str, Any]:
    """Coerce a request body into a mapping (dict or JSON text)."""

    if body is None:
        return {}
    if isinstance(body, Mapping):
        return body
    if isinstance(body, (bytes, str)):
        try:
            decoded = json.loads(body)
        except ValueError as exc:
            raise RetrievalSettingsError(
                f"request body is not valid JSON: {exc}"
            ) from exc
        if isinstance(decoded, Mapping):
            return decoded
        raise RetrievalSettingsError("request body must be a JSON object")
    raise RetrievalSettingsError(
        f"request body must be a JSON object, got {type(body).__name__}"
    )


class RetrievalAdminRoutes:
    """The administrative route handlers plus their in-memory job registry.

    Construct one instance per target repository; the instance holds
    the current settings location and the queued-job bookkeeping the
    ``jobs/<id>`` endpoint reports on.
    """

    def __init__(
        self,
        *,
        target_repo: Path | None = None,
        caller_capability_provider: Callable[[], str] | None = None,
    ) -> None:
        self._target_repo = Path(target_repo) if target_repo else Path.cwd()
        self._caller_capability_provider = caller_capability_provider or (
            lambda: ADMIN_CAPABILITY
        )
        self._jobs: dict[str, dict[str, Any]] = {}
        self._jobs_lock = threading.RLock()
        self.job_executor: Callable[[str, Mapping[str, Any]], None] | None = None
        self.settings_changed: Callable[[RetrievalSettings, Mapping[str, Any]], None] | None = None
        self.knowledge_sync = None

    # -- introspection -----------------------------------------------

    @property
    def target_repo(self) -> Path:
        return self._target_repo

    @property
    def caller_capability(self) -> str:
        """The capability string the current caller reports."""

        capability = self._caller_capability_provider()
        return str(capability).strip().lower() if capability else ""

    def current_settings(self) -> RetrievalSettings:
        """The persisted settings for the bound target repository."""

        return load_retrieval_settings(self._target_repo)

    # -- authorisation ------------------------------------------------

    def _forbidden(
        self, *, method: str, path: str, operation: str,
    ) -> RouteResponse:
        caller = self.caller_capability
        return RouteResponse.error(
            403,
            error=(
                f"{operation} requires the {ADMIN_CAPABILITY!r} capability; "
                f"caller has {caller!r}"
            ),
            code="admin-capability-required",
            details={
                "required_capability": ADMIN_CAPABILITY,
                "caller_capability": caller,
                "method": method,
                "path": path,
                "operation": operation,
            },
        )

    def _authorize_admin(
        self, *, method: str, path: str, operation: str,
    ) -> Optional[RouteResponse]:
        """Return the 403 response when the caller is not an administrator."""

        if self.caller_capability == ADMIN_CAPABILITY:
            return None
        return self._forbidden(method=method, path=path, operation=operation)

    # -- job registry --------------------------------------------------

    def enqueue_job(self, kind: str, **details: Any) -> str:
        """Register a queued job and return its ``job_id``."""

        with self._jobs_lock:
            if kind == 'knowledge.restore':
                for active in self._jobs.values():
                    # Each registry is bound to one target. Interrupt is a
                    # request to expedite an existing restore, not its identity.
                    if active['kind'] == kind and active['status'] in {'queued', 'running'}:
                        if details.get('interrupt'):
                            active['details']['interrupt'] = True
                            interrupt = getattr(self, 'interrupt_refresh', None)
                            if interrupt is not None:
                                interrupt()
                        return active['job_id']
            job_id = f"job-{secrets.token_hex(8)}"
            self._jobs[job_id] = {
                "job_id": job_id,
                "kind": kind,
                "status": "queued",
                "progress_pct": 0,
                "message": f"{kind} queued",
                "details": dict(details),
            }
            self._persist_job(job_id)
        if self.job_executor is not None:
            def execute():
                self.set_job_progress(job_id, status="running", message=f"{kind} running")
                try:
                    with self._jobs_lock:
                        execution_details = dict(self._jobs[job_id]['details'])
                    if kind == 'knowledge.restore' and getattr(self, 'restore_progress_supported', False):
                        execution_details['_status'] = lambda message: self.set_job_progress(job_id, message=message)
                    result = self.job_executor(kind, execution_details)
                except Exception as exc:
                    message = str(exc)
                    if kind.startswith('knowledge.'):
                        from pi_platform.adapters.sync.portable_format import PortableSnapshotError
                        from pi_platform.ports import ApprovalRejected
                        message = ('Retained generated files require owner-reviewed cleanup; review Git history before retrying'
                            if isinstance(exc, PortableSnapshotError) and 'cleanup' in str(exc) else
                            'Publication approval expired. Review the current Git proposal and submit it again.'
                            if isinstance(exc, ApprovalRejected) and exc.reason == 'expired' else
                            'Knowledge operation failed; review project settings, authorization and snapshot compatibility')
                    self.set_job_progress(job_id, status="failed", message=message)
                else:
                    if result is not None:
                        self._jobs[job_id]['result'] = result
                    self.set_job_progress(job_id, status="completed", progress_pct=100, message=f"{kind} completed")
            threading.Thread(target=execute, name=f"pi-admin-{job_id}", daemon=True).start()
        return job_id

    def set_job_progress(
        self,
        job_id: str,
        *,
        status: str | None = None,
        progress_pct: int | None = None,
        message: str | None = None,
    ) -> bool:
        """Update a queued job; ``False`` when the job is unknown."""

        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if status is not None:
                job["status"] = status
            if progress_pct is not None:
                job["progress_pct"] = int(progress_pct)
            if message is not None:
                job["message"] = message
            self._persist_job(job_id)
            return True

    def _persist_job(self, job_id):
        if self.knowledge_sync is not None and (self._jobs[job_id]['kind'].startswith('knowledge.') or self._jobs[job_id]['kind'] == 'reindex'):
            self.knowledge_sync.save_job(self.job_view(job_id))

    def job_view(self, job_id: str) -> Optional[dict[str, Any]]:
        """The ``{job_id, status, progress_pct, message}`` projection."""

        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return self.knowledge_sync.read_job(job_id) if self.knowledge_sync is not None else None
            return {
                "job_id": job["job_id"],
                "status": job["status"],
                "progress_pct": job["progress_pct"],
                "message": job["message"],
                **({'result': job['result']} if 'result' in job else {}),
            }

    def handle_knowledge(self, method, path, body=None):
        from pi_platform.adapters.runtime.sqlite_ingestion_cache import IndexingStateError
        denied = self._authorize_admin(method=method, path=path, operation='project knowledge')
        if denied is not None:
            return denied
        if self.knowledge_sync is None:
            return RouteResponse.error(503, error='Knowledge workflow is unavailable', code='knowledge-unavailable')
        prefix = '/api/v1/admin/knowledge/'
        operation = path.removeprefix(prefix)
        try:
            payload = _as_mapping(body)
            if operation == 'settings' and method == 'GET':
                return RouteResponse.ok(self.knowledge_sync.settings())
            if operation == 'status' and method == 'GET':
                status = self.knowledge_sync.status()
                retry_status = getattr(self, 'indexing_retry_status', None)
                if retry_status is not None:
                    status = {**status, 'indexRetry': retry_status()}
                return RouteResponse.ok(status)
            if operation == 'settings' and method == 'PUT':
                return RouteResponse.ok(self.knowledge_sync.save_settings(dict(payload)))
            if operation == 'source-review' and method == 'POST':
                return RouteResponse.ok(self.knowledge_sync.review_source(payload.get('path'), payload.get('classification')))
            if operation.startswith('proposals/') and method == 'GET':
                return RouteResponse.ok(self.knowledge_sync.proposal(operation.removeprefix('proposals/')))
            if operation in {'restore', 'export', 'publish', 'reindex'} and method == 'POST':
                details = {}
                if operation == 'export' and not self.knowledge_sync.settings()['share_enabled']:
                    return RouteResponse.error(409, error='Enable safe Git export in Sharing preferences first. Reindex once if older results need portable identities.', code='sharing-disabled')
                if operation == 'publish':
                    snapshot_id = payload.get('snapshotId')
                    if not isinstance(snapshot_id, str):
                        raise ValueError('Review the current proposal before publishing')
                    proposal = self.knowledge_sync.proposal_metadata(
                        payload.get('stagingId'), snapshot_id=snapshot_id)
                    details = {key: proposal[key] for key in ('stagingId', 'snapshotId')}
                elif operation == 'restore' and set(payload) == {'interrupt'} and isinstance(payload['interrupt'], bool):
                    details = {'interrupt': payload['interrupt']}
                elif payload:
                    raise ValueError('Operation takes no parameters; use project settings')
                job = self.enqueue_job('reindex' if operation == 'reindex' else 'knowledge.' + operation, **details)
                return RouteResponse.ok({'job_id': job, 'status': 'queued'}, status=202)
        except IndexingStateError:
            return RouteResponse.error(409, error='Knowledge operation is busy; retry after current work finishes', code='knowledge-busy')
        except (ValueError, OSError, TypeError):
            return RouteResponse.error(400, error='Invalid knowledge request or unavailable proposal; review settings and authorization',
                                       code='invalid-knowledge-request')
        return RouteResponse.error(405, error='Unsupported knowledge operation or method', code='method-not-allowed')

    # -- handlers -------------------------------------------------------

    def handle_source_encodings(self, method, body=None):
        denied = self._authorize_admin(method=method, path=SOURCE_ENCODINGS_PATH, operation='source encoding policy')
        if denied is not None:
            return denied
        from pi_platform.core.ingest.source_decoding_policy import (
            SourceDecodingPolicy, POLICY_PATH, preview_policy, supported_legacy_encodings,
        )
        import os
        cache = (self.knowledge_sync.cache if self.knowledge_sync is not None else
                 self.target_repo / '.project-intelligence-cache')
        path = Path(cache) / POLICY_PATH
        try:
            if path.parent.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(Path(cache).resolve()):
                raise ValueError('Unsafe encoding policy location')
            if method == 'GET':
                policy = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'schema_version': 1, 'rules': []}
                SourceDecodingPolicy.from_dict(policy)
                retry = Path(cache) / 'index-retry.json'
                return RouteResponse.ok({
                    'policy': policy, 'encodings': supported_legacy_encodings(),
                    'retry': json.loads(retry.read_text(encoding='utf-8')) if retry.exists() else None,
                })
            payload = dict(_as_mapping(body))
            if len(json.dumps(payload).encode('utf-8')) > 131072:
                raise ValueError('Oversized encoding policy')
            policy = SourceDecodingPolicy.from_dict(payload)
            from pi_platform.core.orchestration.repository_indexing import _family
            preview = preview_policy(self.target_repo, policy, family_resolver=_family)
            if method == 'PUT':
                if preview['failed']:
                    return RouteResponse.error(409, error='Some matched sources cannot decode or use a different format parser; review rules', code='encoding-preview-failed', details=preview)
                from pi_platform.adapters.fs.private_cache import ensure_private_cache
                ensure_private_cache(self.target_repo, cache)
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_name(path.name + '.' + secrets.token_hex(8) + '.tmp')
                try:
                    temporary.write_text(json.dumps(payload, sort_keys=True, ensure_ascii=True), encoding='utf-8')
                    os.replace(temporary, path)
                finally:
                    temporary.unlink(missing_ok=True)
            return RouteResponse.ok({**preview, 'saved': method == 'PUT', 'nextAction': 'Reindex to apply saved rules'})
        except (ValueError, OSError):
            return RouteResponse.error(400, error='Invalid or conflicting source encoding policy; use relative patterns and supported codecs', code='invalid-encoding-policy')

    def handle_get_retrieval(self, body: Any = None) -> RouteResponse:
        """``GET /api/v1/admin/retrieval`` — current settings."""

        denied = self._authorize_admin(
            method="GET", path=RETRIEVAL_PATH, operation="retrieval settings read",
        )
        if denied is not None:
            return denied
        settings = self.current_settings().as_dict()
        if os.environ.get('PI_EMBED_POOL_PLAN') and settings['embedding_model_alias'] == 'gemma':
            from pi_platform.adapters.orchestration.managed_runtime import load_json, selection_path
            settings['device'] = load_json(selection_path(self.target_repo)).get('embedding_device', 'auto')
        return RouteResponse.ok(settings)

    def handle_put_retrieval(self, body: Any = None) -> RouteResponse:
        """``PUT /api/v1/admin/retrieval`` — update the settings.

        A model switch (or any other settings change) is refused with
        403 unless the caller reports the ``administrator`` capability;
        an ordinary ``coding-agent`` caller receives the structured
        authorisation error.
        """

        denied = self._authorize_admin(
            method="PUT", path=RETRIEVAL_PATH, operation="retrieval settings update",
        )
        if denied is not None:
            return denied
        try:
            patch = _as_mapping(body)
        except RetrievalSettingsError as exc:
            return RouteResponse.error(
                400, error=str(exc), code="invalid-request",
                details={"path": RETRIEVAL_PATH},
            )
        merged = dict(self.current_settings().as_dict())
        for key, value in patch.items():
            if key in ("model", "model_id", "embedding_model"):
                merged["embedding_model_alias"] = value
            else:
                merged[key] = value
        try:
            settings = validate_retrieval_settings(merged)
        except RetrievalSettingsError as exc:
            return RouteResponse.error(
                400,
                error=str(exc),
                code="invalid-retrieval-settings",
                details={"path": RETRIEVAL_PATH, "payload": dict(patch)},
            )
        try:
            save_retrieval_settings(settings, self._target_repo)
        except RetrievalSettingsError as exc:
            return RouteResponse.error(
                500,
                error=str(exc),
                code="settings-write-failed",
                details={"path": RETRIEVAL_PATH},
            )
        if self.settings_changed is not None:
            self.settings_changed(settings, patch)
        return RouteResponse.ok(settings.as_dict())

    def handle_models_pull(self, body: Any = None) -> RouteResponse:
        """``POST /api/v1/admin/models/pull`` — queue a model pull job."""

        denied = self._authorize_admin(
            method="POST", path=MODELS_PULL_PATH, operation="model pull",
        )
        if denied is not None:
            return denied
        try:
            payload = _as_mapping(body)
        except RetrievalSettingsError as exc:
            return RouteResponse.error(
                400, error=str(exc), code="invalid-request",
                details={"path": MODELS_PULL_PATH},
            )
        alias = payload.get("alias")
        if alias is None:
            return RouteResponse.error(
                400,
                error="request body must include the model 'alias'",
                code="invalid-request",
                details={"path": MODELS_PULL_PATH, "field": "alias"},
            )
        try:
            normalise_model_alias(alias)
        except RetrievalSettingsError as exc:
            return RouteResponse.error(
                400,
                error=str(exc),
                code="unknown-model-alias",
                details={"path": MODELS_PULL_PATH, "alias": str(alias)},
            )
        job_id = self.enqueue_job("models.pull", alias=str(alias))
        return RouteResponse(
            status=202,
            body={"job_id": job_id, "status": "queued"},
        )

    def handle_reindex(self, body: Any = None) -> RouteResponse:
        """``POST /api/v1/admin/reindex`` — queue a reindex job."""

        denied = self._authorize_admin(
            method="POST", path=REINDEX_PATH, operation="reindex",
        )
        if denied is not None:
            return denied
        job_id = self.enqueue_job("reindex")
        return RouteResponse(
            status=202,
            body={"job_id": job_id, "status": "queued"},
        )

    def handle_job_status(self, job_id: str, body: Any = None) -> RouteResponse:
        """``GET /api/v1/admin/jobs/<job_id>`` — job progress."""

        denied = self._authorize_admin(
            method="GET", path=JOBS_PREFIX + job_id, operation="job status read",
        )
        if denied is not None:
            return denied
        view = self.job_view(job_id)
        if view is None:
            return RouteResponse.error(
                404,
                error=f"unknown job {job_id!r}",
                code="job-not-found",
                details={"job_id": job_id},
            )
        return RouteResponse.ok(view)

    # -- route table -----------------------------------------------------

    def route_table(
        self,
    ) -> dict[tuple[str, str], Callable[[Any], RouteResponse]]:
        """The fixed ``(METHOD, path) -> handler`` route table."""

        return {
            ("GET", RETRIEVAL_PATH): self.handle_get_retrieval,
            ("GET", SOURCE_ENCODINGS_PATH): lambda body: self.handle_source_encodings('GET', body),
            ("POST", SOURCE_ENCODINGS_PATH): lambda body: self.handle_source_encodings('POST', body),
            ("PUT", SOURCE_ENCODINGS_PATH): lambda body: self.handle_source_encodings('PUT', body),
            ("PUT", RETRIEVAL_PATH): self.handle_put_retrieval,
            ("POST", MODELS_PULL_PATH): self.handle_models_pull,
            ("POST", REINDEX_PATH): self.handle_reindex,
        }


def build_route_table(
    routes: RetrievalAdminRoutes,
) -> dict[tuple[str, str], Callable[[Any], RouteResponse]]:
    """Return the route table for ``routes`` (the dispatcher's map)."""

    return routes.route_table()


def create_dispatcher(
    routes: RetrievalAdminRoutes,
    *,
    table: Mapping[tuple[str, str], Callable[[Any], RouteResponse]] | None = None,
    fallback: Callable[..., Any] | None = None,
) -> Callable[[str, str, Any], Any]:
    """Build ``dispatch(method, path, body=None)`` over ``routes``.

    Paths under ``/api/v1/admin/`` are matched against the route
    table (with ``/api/v1/admin/jobs/<job_id>`` handled by pattern);
    every other path is passed through to ``fallback`` (``None``
    passes the call through untouched by returning ``None``).
    """

    route_table = dict(table) if table is not None else routes.route_table()

    def dispatch(method: str, path: str, body: Any = None) -> Any:
        verb = (method or "").upper()
        if not str(path).startswith(ADMIN_PREFIX):
            if fallback is None:
                return None
            return fallback(method, path, body)
        if path.startswith('/api/v1/admin/knowledge/'):
            return routes.handle_knowledge(verb, path, body)
        if (verb, path) in route_table:
            return route_table[(verb, path)](body)
        if path in _FIXED_ADMIN_PATHS:
            return RouteResponse.error(
                405,
                error=f"method {verb!r} is not allowed for {path}",
                code="method-not-allowed",
                details={
                    "method": verb,
                    "path": path,
                    "allowed": sorted(
                        m for (m, p) in route_table if p == path
                    ),
                },
            )
        if path.startswith(JOBS_PREFIX):
            job_id = path[len(JOBS_PREFIX):]
            if not job_id or "/" in job_id:
                return RouteResponse.error(
                    404,
                    error=f"unknown admin path {path!r}",
                    code="route-not-found",
                    details={"method": verb, "path": path},
                )
            if verb != "GET":
                return RouteResponse.error(
                    405,
                    error=f"method {verb!r} is not allowed for {path}",
                    code="method-not-allowed",
                    details={"method": verb, "path": path, "allowed": ["GET"]},
                )
            return routes.handle_job_status(job_id, body)
        return RouteResponse.error(
            404,
            error=f"unknown admin path {path!r}",
            code="route-not-found",
            details={"method": verb, "path": path},
        )

    return dispatch


def register_routes(
    app: Callable[..., Any],
    *,
    caller_capability_provider: Callable[[], str],
    target_repo: Path | None = None,
    routes: RetrievalAdminRoutes | None = None,
) -> Callable[[str, str, Any], Any]:
    """Register the administrative routes and return the dispatcher.

    ``app`` serves two compatible roles:

    * an object exposing ``add_route(path, method, handler)`` gets
      every fixed admin route registered on it (blueprint-free,
      Flask-like);
    * a plain callable is used as the pass-through target for every
      path the admin dispatcher does not recognise.

    ``caller_capability_provider`` returns the caller's capability
    string (``"administrator"`` vs e.g. ``"coding-agent"``) and is
    consulted on every admin request.
    """

    admin_routes = routes or RetrievalAdminRoutes(
        target_repo=target_repo,
        caller_capability_provider=caller_capability_provider,
    )
    table = admin_routes.route_table()
    add_route = getattr(app, "add_route", None)
    if callable(add_route):
        for (method, path), handler in table.items():
            add_route(path, method, handler)
    fallback = app if callable(app) else None
    return create_dispatcher(admin_routes, table=table, fallback=fallback)
