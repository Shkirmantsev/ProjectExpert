"""HTTP adapter for the UI API (architecture §57, §44.3).

This module is an adapter: it translates HTTP into ``RestApiPort`` calls and
never owns domain behaviour. It uses the Python standard library only, binds to
the loopback interface by default and supports optional bearer authentication.
"""

from __future__ import annotations

import dataclasses
import hmac
import json
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlparse

from pi_platform.ports import RuntimeNotReadyError, ReadinessSnapshot
from pi_platform.core.ui.rest_service import UiOperationDenied
from pi_platform.ports.ui.rest_api import (
    AgentDelegationRequest,
    GraphRequest,
    MaterializeRequest,
    QueryRequest,
    QueryResult,
    RestApiPort,
    RetrieveRequest,
    UiActor,
    WikiRequest,
)

__all__ = ["UiHttpServer", "DEFAULT_HOST", "STATIC_ROOT"]

DEFAULT_HOST = "127.0.0.1"
STATIC_ROOT = Path(__file__).resolve().parent / "static"

_VIEWER_GET = frozenset({
    "/api/v1/sources", "/api/v1/project-version", "/api/v1/indexing-status",
    "/api/v1/knowledge-status",
})
_VIEWER_POST = frozenset({"/api/v1/query", "/api/v1/retrieve", "/api/v1/graph", "/api/v1/wiki"})

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


def _jsonable(value: Any) -> Any:
    """Convert a result payload into JSON-serialisable primitives."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return _jsonable(
            {k: v for k, v in vars(value).items() if not k.startswith("_")}
        )
    return str(value)


class UiHttpServer:
    """Threaded stdlib HTTP server exposing the UI API and the static UI."""

    def __init__(
        self,
        service: RestApiPort,
        *,
        host: str = DEFAULT_HOST,
        port: int = 0,
        token: Optional[str] = None,
        static_root: Optional[Path] = None,
        readiness: Optional[Callable[[], bool]] = None,
        actor: Optional[UiActor] = None,
        openai_compat: Optional[Any] = None,
        mcp_server: Optional[Any] = None,
        skill_plane: Optional[Any] = None,
        a2a_adapter: Optional[Any] = None,
        agent_card: Optional[Any] = None,
    ) -> None:
        self.service = service
        self.host = host
        self._requested_port = port
        configured_token = token if token is not None else os.environ.get("PI_UI_TOKEN")
        if configured_token and not configured_token.strip():
            raise ValueError("PI_UI_TOKEN cannot contain only whitespace")
        self.token = configured_token or None
        self.static_root = Path(static_root) if static_root else STATIC_ROOT
        self._readiness = readiness or (lambda: False)
        from .composition import PublishedRetrieval
        self._published_search = isinstance(getattr(service, '_retrieval', None), PublishedRetrieval)
        self.openai_compat = openai_compat
        self.mcp_server = mcp_server
        self.skill_plane = skill_plane
        self.a2a_adapter = a2a_adapter
        self.agent_card = agent_card
        self.actor = actor or UiActor(
            actor_type="human",
            actor_id=os.environ.get("PI_UI_ACTOR_ID", "operator"),
            role=os.environ.get("PI_UI_ROLE", "administrator"),
        )
        self.target_repo = Path(
            getattr(service, "_repo_root", None) or Path.cwd()
        ).resolve()
        from pi_platform.adapters.orchestration.managed_runtime import load_json, selection_path
        persisted = load_json(selection_path(self.target_repo))
        self.service._runtime_overrides = {
            **persisted, **getattr(self.service, "_runtime_overrides", {}),
        }
        from pi_platform.adapters.ui.retrieval_admin_routes import (
            RetrievalAdminRoutes,
        )
        from pi_platform.core.retrieval.first_start_wizard import (
            FirstStartWizard,
        )

        self._admin_capability = threading.local()
        self.admin_routes = RetrievalAdminRoutes(target_repo=self.target_repo,
            caller_capability_provider=lambda: getattr(self._admin_capability, 'value', 'viewer'))
        self.admin_routes.settings_changed = self.apply_runtime_settings
        self.refresh_requested = None
        self.indexing_control = None
        self.source_exclusion_cache = None
        self.wizard = FirstStartWizard()
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def apply_runtime_settings(self, settings, changed_fields, *, request_refresh=True) -> None:
        """An explicit operator action is a command override for this process.

        Environment defaults apply at startup; later operator choices persist
        across branch refreshes without mutating the process environment.
        """
        from contextlib import nullcontext
        readiness = getattr(self.service, "_readiness", None)
        guard = readiness.configuration_lock if readiness is not None else nullcontext()
        with guard:
            overrides = dict(getattr(self.service, "_runtime_overrides", {}))
            if set(changed_fields) & {"model", "model_id", "embedding_model", "embedding_model_alias"}:
                overrides["embedding_model"] = settings.embedding_model_alias
            if set(changed_fields) & {"device", "embedding_device"}:
                overrides["embedding_device"] = settings.device
            if set(changed_fields) & {"document_processing_enabled", "docling_enabled"}:
                overrides["docling_enabled"] = settings.document_processing_enabled
            self.service._runtime_overrides = overrides
            from pi_platform.adapters.orchestration.managed_runtime import save_json, selection_path
            save_json(selection_path(self.target_repo), overrides)
            if readiness is not None:
                readiness.configuration_epoch += 1
                readiness.begin_refresh()
            if request_refresh and self.refresh_requested is not None:
                self.refresh_requested()

    # -- lifecycle -----------------------------------------------------
    def start_background(self) -> "UiHttpServer":
        if self._httpd is not None:
            raise RuntimeError("server already started")
        handler = _build_handler(self)
        self._httpd = ThreadingHTTPServer((self.host, self._requested_port), handler)
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="pi-ui-server", daemon=True
        )
        self._thread.start()
        return self

    def serve_forever(self) -> None:  # pragma: no cover - blocking entry point
        handler = _build_handler(self)
        self._httpd = ThreadingHTTPServer((self.host, self._requested_port), handler)
        self._httpd.serve_forever()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1] if self._httpd else self._requested_port

    @property
    def address(self) -> str:
        return f"http://{self.host}:{self.port}"

    def __enter__(self) -> "UiHttpServer":  # pragma: no cover - convenience
        return self.start_background()

    def __exit__(self, *exc: object) -> None:  # pragma: no cover - convenience
        self.stop()


def _build_handler(server: UiHttpServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ProjectExpertUI/1.0"

        # -- plumbing ---------------------------------------------------
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # keep the container log free of per-request noise

        def _send(self, status: HTTPStatus, payload: Any, *, content_type: str | None = None) -> None:
            if content_type is None:
                body = json.dumps(_jsonable(payload), indent=2).encode("utf-8")
                content_type = "application/json; charset=utf-8"
            else:
                body = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _authorised(self) -> bool:
            if not server.token:
                return True
            header = self.headers.get("Authorization", "")
            expected = f"Bearer {server.token}"
            return hmac.compare_digest(header.encode(), expected.encode())

        def _same_origin_write(self) -> bool:
            """Protect browser writes independently of the listening address."""
            if self.headers.get('Sec-Fetch-Site', 'none') not in {'same-origin', 'none'}:
                return False
            origins = self.headers.get_all('Origin') or []
            if not origins:
                return True
            hosts = self.headers.get_all('Host') or []
            if len(origins) != 1 or len(hosts) != 1:
                return False
            try:
                origin = urlparse(origins[0])
                return (origin.scheme in {'http', 'https'} and origin.username is None
                        and origin.netloc.lower() == hosts[0].lower()
                        and origin.path in {'', '/'} and not origin.query and not origin.fragment)
            except ValueError:
                return False

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}
            return parsed if isinstance(parsed, dict) else {}

        def _dispatch(self, fn: Callable[[], Any]) -> None:
            try:
                self._send(HTTPStatus.OK, fn())
            except RuntimeNotReadyError as exc:
                detail = str(exc) if self._authorised() else "Project search is unavailable"
                self._send(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime-not-ready", "detail": detail})
            except UiOperationDenied as denied:
                self._send(
                    HTTPStatus.FORBIDDEN,
                    {"error": "denied", "operation": denied.operation, "reason": denied.reason},
                )
            except NotImplementedError as exc:
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found", "detail": str(exc)})
            except Exception as exc:  # noqa: BLE001 - adapter boundary
                self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        # -- routes -----------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == '/api/v1/ui-version':
                import hashlib
                digest = hashlib.sha256()
                for name in ('index.html', 'styles.css', 'app.js'):
                    asset = server.static_root / name
                    if asset.is_file():
                        digest.update(name.encode() + b'\0' + asset.read_bytes())
                self._send(HTTPStatus.OK, {'ui_contract': 'knowledge-sync/2', 'ui_build': digest.hexdigest(),
                    'knowledge_operations': server.admin_routes.knowledge_sync is not None})
                return
            if path == "/api/v1/auth-status":
                admin = self._admin_request()
                tokenless_admin = not server.token and admin
                self._send(HTTPStatus.OK, {
                    "token_required": bool(server.token),
                    # Compatibility for older frontends. This now means access
                    # without a bearer on any configured interface.
                    "local_owner_access": tokenless_admin,
                    "admin_access": admin,
                    "access_mode": "open-admin" if tokenless_admin else "administrator" if admin else "viewer",
                })
                return
            if path.startswith("/v1/") and server.openai_compat is not None:
                # The OpenAI-compatible shim is auth-gated by the same
                # bearer token as ``/api/v1/*`` when a token is configured.
                # Without a configured token the open-webui-adapter profile is
                # itself disabled, so the shim is unreachable.
                if not self._authorised():
                    self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                status, body = server.openai_compat.handle(path)
                self._send(HTTPStatus(status), body)
                return
            if path in ("/mcp", "/mcp/") and server.mcp_server is not None:
                if not self._authorised():
                    self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                # Stateless Streamable HTTP has no server-initiated SSE stream.
                # Returning discovery JSON here makes SDKs misidentify this as SSE.
                self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Use POST for MCP requests"})
                return
            if path == "/.well-known/agent-card.json" and server.agent_card is not None:
                if not server.agent_card.is_published():
                    self._send(HTTPStatus.NOT_FOUND, {"error": "not found", "path": path})
                    return
                card = server.agent_card.build_agent_card()
                self._send(HTTPStatus.OK, card.as_dict())
                return
            if path == "/health":
                self._send(HTTPStatus.OK, {"status": "ok", "ready": bool(server._readiness())})
                return
            if path == "/health/ready":
                ready = bool(server._readiness())
                self._send(
                    HTTPStatus.OK if ready else HTTPStatus.SERVICE_UNAVAILABLE,
                    {"ready": ready},
                )
                return
            if path.startswith("/api/v1/"):
                if path not in _VIEWER_GET and not self._authorised():
                    self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                if self._try_admin_or_wizard("GET", path, None):
                    return
                self._dispatch(lambda: _get_route(server, self, path))
                return
            self._serve_static(path)

        def do_DELETE(self) -> None:  # noqa: N802
            if urlparse(self.path).path in ("/mcp", "/mcp/"):
                if not self._authorised():
                    self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Stateless MCP has no sessions to delete"})
                return
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_PUT(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if not path.startswith("/api/v1/"):
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found", "path": path})
                return
            if not self._authorised():
                self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                return
            body = self._body()
            if self._try_admin_or_wizard("PUT", path, body):
                return
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found", "path": path})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path.startswith("/v1/") and server.openai_compat is not None:
                if not self._authorised():
                    self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                if self.headers.get("X-ProjectExpert-Chat"):
                    self._send(HTTPStatus.BAD_REQUEST, {"error": {"message": "Chat endpoint points back to ProjectExpert. Use a chat model server."}})
                    return
                if not server._published_search and not server._readiness():
                    self._send(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime-not-ready"})
                    return
                payload = self._body()
                try:
                    status, body = server.openai_compat.handle(path, payload)
                except RuntimeNotReadyError as exc:
                    self._send(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime-not-ready", "detail": str(exc)})
                    return
                except Exception as exc:
                    self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": {"message": str(exc)}})
                    return
                if status == 200 and path == "/v1/chat/completions" and payload.get("stream"):
                    # Retrieval is computed once; SSE frames transport the result.
                    events = []
                    for delta, finish in (({"role": "assistant"}, None),
                                          ({"content": body["choices"][0]["message"]["content"]}, None),
                                          ({}, "stop")):
                        chunk = {"id": body["id"], "object": "chat.completion.chunk",
                                 "created": body["created"], "model": body["model"],
                                 "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                        events.append("data: " + json.dumps(chunk) + "\n\n")
                    self._send(HTTPStatus.OK, ("".join(events) + "data: [DONE]\n\n").encode(), content_type="text/event-stream")
                else:
                    self._send(HTTPStatus(status), body)
                return
            if path in ("/mcp", "/mcp/") and server.mcp_server is not None:
                if not self._authorised():
                    self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                body = self._body()
                response = server.mcp_server.handle_jsonrpc(
                    body, skill_plane=server.skill_plane,
                )
                if "id" not in body:
                    self._send(HTTPStatus.ACCEPTED, b"", content_type="application/json")
                else:
                    self._send(HTTPStatus.OK, response)
                return
            if path == "/a2a/v1/tasks:send" and server.a2a_adapter is not None:
                if not self._authorised():
                    self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return
                status, payload = _handle_a2a_post(server, self, self._body())
                self._send(status, payload)
                return
            if not path.startswith("/api/v1/"):
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found", "path": path})
                return
            if path not in _VIEWER_POST and not self._authorised():
                self._send(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                return
            body = self._body()
            if self._try_admin_or_wizard("POST", path, body):
                return
            self._dispatch(lambda: _post_route(server, self, path, body))

        def _resolve_caller_capability(self) -> str:
            administrator_roles = {"admin", "administrator", "operator"}
            if server.actor.role not in administrator_roles:
                return server.actor.role or "viewer"
            for name in ("X-Actor-Capability", "X-Actor-Role"):
                for value in self.headers.get_all(name) or []:
                    cap = value.strip().lower()
                    if cap and cap not in administrator_roles:
                        return cap
            return "administrator"

        def _admin_request(self) -> bool:
            return self._authorised() and self._resolve_caller_capability() == "administrator"

        def _request_actor(self) -> UiActor:
            if server.actor.role == 'administrator' and not self._admin_request():
                return dataclasses.replace(server.actor, role='viewer')
            return server.actor

        def _try_admin_or_wizard(self, method: str, path: str, body: Any) -> bool:
            protected = (path.startswith('/api/v1/admin/')
                         or (path == '/api/v1/wizard' and method != 'GET')
                         or (path == '/api/v1/materialize' and method == 'POST'))
            mutation = method != 'GET' and (protected or path == '/api/v1/agent-delegation')
            if mutation and not server.token and not self._same_origin_write():
                self._send(HTTPStatus.FORBIDDEN, {'error': 'Cross-origin request denied', 'code': 'cross-origin'})
                return True
            if protected and not self._admin_request():
                self._send(HTTPStatus.FORBIDDEN, {
                    'error': 'Administrator access required.',
                    'code': 'admin-capability-required',
                    'details': {'required_capability': 'administrator', 'method': method, 'path': path},
                })
                return True
            if path in ("/api/v1/admin/indexing", "/api/v1/admin/source-exclusions"):
                if method not in ("GET", "PUT"):
                    self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Use GET or PUT"})
                    return True
                try:
                    if path.endswith("/indexing"):
                        controller = server.indexing_control
                        if controller is None:
                            self._send(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Indexing controls unavailable"})
                            return True
                        if method == "GET":
                            result = controller.indexing_control_status()
                        else:
                            if not isinstance(body, dict) or type(body.get("paused")) is not bool:
                                raise ValueError("Provide a boolean paused setting")
                            result = controller.set_indexing_paused(body["paused"])
                    else:
                        from pi_platform.core.ingest.source_exclusions import (
                            DEFAULT_SOURCE_MASKS, load_source_masks, save_source_masks,
                        )

                        cache = server.source_exclusion_cache
                        if cache is None:
                            self._send(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Source exclusion controls unavailable"})
                            return True
                        if method == "GET":
                            patterns = load_source_masks(cache)
                        else:
                            if not isinstance(body, dict):
                                raise ValueError("Provide a source exclusion settings object")
                            patterns = save_source_masks(cache, body.get("patterns"))
                        result = {"patterns": patterns, "defaults": DEFAULT_SOURCE_MASKS}
                    self._send(HTTPStatus.OK, result)
                except ValueError as exc:
                    self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                except OSError:
                    self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Could not access local indexing settings"})
                return True
            if path == "/api/v1/admin/runtime":
                from pi_platform.adapters.orchestration.managed_runtime import capabilities
                self._send(HTTPStatus.OK if method == "GET" else HTTPStatus.METHOD_NOT_ALLOWED,
                           capabilities() if method == "GET" else {"error": "Use GET"})
                return True
            if path in ("/api/v1/admin/chat", "/api/v1/admin/chat/test"):
                connection = getattr(server.service, "_chat_connection", None)
                if connection is None:
                    self._send(HTTPStatus.NOT_FOUND, {"error": "Chat configuration is unavailable in this service."})
                    return True
                from pi_platform.adapters.orchestration.chat_connection import ChatConnectionError
                try:
                    if method == "GET" and path == "/api/v1/admin/chat":
                        self._send(HTTPStatus.OK, connection.public_settings())
                    elif method == "PUT" and path == "/api/v1/admin/chat":
                        self._send(HTTPStatus.OK, connection.save(body or {}))
                    elif method == "POST" and path.endswith("/test"):
                        self._send(HTTPStatus.OK, connection.test())
                    else:
                        self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed"})
                except (ValueError, ChatConnectionError) as exc:
                    self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return True
            if path == "/api/v1/wizard":
                from pi_platform.core.control.retrieval_settings import (
                    save_retrieval_settings,
                )
                from pi_platform.core.retrieval.first_start_wizard import (
                    WizardValidationError,
                )

                if method == "GET":
                    self._send(HTTPStatus.OK, server.wizard.render(server.target_repo))
                    return True
                if method == "POST":
                    try:
                        submitted = server.wizard.submit(body or {})
                        # A remote host cannot be reconfigured by changing a local preference.
                        # Fail before saving an unsupported request.
                        from pi_platform.adapters.orchestration.managed_runtime import capabilities
                        caps = capabilities()
                        if submitted.embedding_model_alias not in {m['value'] for m in caps['models']}:
                            raise WizardValidationError("Selected embedding binding is not installed")
                        if submitted.device not in caps['devices'][submitted.embedding_model_alias]:
                            raise WizardValidationError("Selected device is unavailable for this embedding binding")
                        if (submitted.embedding_model_alias == 'gemma' and not caps['managed_control']
                                and os.environ.get('PI_LLAMA_ENDPOINT')
                                and submitted.device != os.environ.get('PI_EMBEDDING_DEVICE', 'cpu')):
                            raise WizardValidationError(caps['message'])
                        ready_settings = dataclasses.replace(
                            submitted, bootstrap_state="not-started"
                        )
                        save_retrieval_settings(ready_settings, server.target_repo)
                        has_executor = server.admin_routes.job_executor is not None
                        server.apply_runtime_settings(ready_settings, body or {}, request_refresh=not has_executor)
                        if has_executor:
                            job_id = server.admin_routes.enqueue_job("reindex")
                            self._send(HTTPStatus.ACCEPTED, {**ready_settings.as_dict(), "job_id": job_id})
                        else:
                            self._send(HTTPStatus.OK, ready_settings.as_dict())
                    except WizardValidationError as exc:
                        self._send(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "error": str(exc),
                                "code": "wizard-validation-error",
                                "details": {},
                            },
                        )
                    return True
                self._send(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": f"method {method!r} not allowed", "code": "method-not-allowed", "details": {}},
                )
                return True

            if path.startswith("/api/v1/admin/"):
                from pi_platform.adapters.ui.retrieval_admin_routes import (
                    create_dispatcher,
                )

                server._admin_capability.value = 'administrator'
                try:
                    resp = create_dispatcher(server.admin_routes)(method, path, body)
                finally:
                    del server._admin_capability.value
                if resp is not None:
                    self._send(HTTPStatus(resp.status), resp.body)
                    return True
            return False

        # -- static -----------------------------------------------------
        def _serve_static(self, path: str) -> None:
            relative = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (server.static_root / relative).resolve()
            try:
                target.relative_to(server.static_root.resolve())
            except ValueError:
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found", "path": path})
                return
            if not target.is_file():
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found", "path": path})
                return
            content_type = _CONTENT_TYPES.get(target.suffix, "application/octet-stream")
            self._send(HTTPStatus.OK, target.read_bytes(), content_type=content_type)

    return Handler


def _get_route(server: UiHttpServer, handler: BaseHTTPRequestHandler, path: str) -> Any:
    actor = handler._request_actor()
    if path == "/api/v1/sources":
        return server.service.sources(actor)
    if path == "/api/v1/project-version":
        return server.service.project_version(actor)
    if path == "/api/v1/indexing-status":
        status = server.service.indexing_status(actor)
        if not handler._authorised():
            return _viewer_index_status(status)
        return status
    if path == "/api/v1/knowledge-status":
        return server.service.knowledge_status(actor)
    raise NotImplementedError(f"no such route: GET {path}")


def _viewer_index_status(status):
    """Keep index progress useful without exposing failure paths or runtime configuration."""
    retrieval = status.indexes.get("retrieval", {})
    progress = retrieval.get("indexing_progress", {})
    coverage = retrieval.get("source_coverage", {})
    public = {
        "source_coverage": {key: coverage[key] for key in ("eligible", "indexed", "skipped") if key in coverage},
        "indexed_wiki_pages": retrieval.get("indexed_wiki_pages", 0),
        "portable_catchup": retrieval.get("portable_catchup"),
        "indexing_progress": {
            "state": progress.get("state"),
            "embedding_lanes": progress.get("embedding_lanes"),
            "active_stage": progress.get("active_stage"),
            "stages": [
                {key: stage[key] for key in ("stage", "state", "total_items", "completed_items", "failed_items") if key in stage}
                for stage in progress.get("stages", ())
            ],
        },
    }
    if execution := retrieval.get("execution", {}):
        public["execution"] = {"mode": execution.get("mode", "Unknown")}
        if execution.get("devices"):
            public["execution"]["devices"] = execution["devices"]
    return dataclasses.replace(status, hydration={"in_progress": status.hydration.get("in_progress", False)},
                               indexes={"retrieval": public})


def _post_route(
    server: UiHttpServer, handler: BaseHTTPRequestHandler, path: str, body: dict
) -> Any:
    actor = handler._request_actor()
    uses_published_search = server._published_search and path in {"/api/v1/query", "/api/v1/retrieve", "/api/v1/graph"}
    if path in _VIEWER_POST and path != "/api/v1/wiki" and not uses_published_search and not server._readiness():
        if not handler._authorised():
            raise RuntimeNotReadyError(ReadinessSnapshot(consistent=False, reason="Project search is unavailable"))
        readiness = getattr(server.service, "_readiness", None)
        raise RuntimeNotReadyError(readiness.snapshot() if readiness is not None else ReadinessSnapshot(consistent=False, reason="Project is refreshing or bootstrap failed"))
    if path == "/api/v1/query":
        if not handler._authorised():
            result = server.service.retrieve(actor, RetrieveRequest(
                text=str(body.get("text", "")), top_k=int(body.get("top_k", 10)), filters=body.get("filters"),
            ))
            return QueryResult(mode="RETRIEVAL", results=result.results,
                               provenance=result.results, budget_used=result.budget_used, serving_version=result.serving_version,
                               explanations=result.explanations)
        return server.service.query(
            actor,
            QueryRequest(
                text=str(body.get("text", "")),
                top_k=int(body.get("top_k", 10)),
                filters=body.get("filters"),
            ),
        )
    if path == "/api/v1/retrieve":
        return server.service.retrieve(
            actor,
            RetrieveRequest(
                text=str(body.get("text", "")),
                top_k=int(body.get("top_k", 10)),
                filters=body.get("filters"),
            ),
        )
    if path == "/api/v1/graph":
        return server.service.graph(
            actor, GraphRequest(entity=str(body.get("entity", "")), depth=int(body.get("depth", 1)))
        )
    if path == "/api/v1/wiki":
        return server.service.wiki(
            actor, WikiRequest(query=body.get("query"), id=body.get("id"))
        )
    if path == "/api/v1/materialize":
        return server.service.materialize(
            actor, MaterializeRequest(approval_token=body.get("approval_token"),
                from_active_index=body.get("from_active_index") is True,
                preview=body.get("preview") is True, include_vectors=body.get("include_vectors") is True,
                staging_id=body.get("staging_id"))
        )
    if path == "/api/v1/agent-delegation":
        return server.service.agent_delegation(
            actor,
            AgentDelegationRequest(
                task=str(body.get("task", "")), target=body.get("target")
            ),
        )
    raise NotImplementedError(f"no such route: POST {path}")


def _handle_a2a_post(
    server: UiHttpServer, handler: BaseHTTPRequestHandler, body: dict
) -> tuple[HTTPStatus, Any]:
    from pi_platform.adapters.a2a.envelope import (
        parse_task_envelope,
        serialise_task_result,
    )
    from pi_platform.ports.a2a import (
        A2aError,
        A2aForbidden,
        A2aLimitExceeded,
        A2aUnauthorized,
        A2aUnsupported,
        A2aVersionIncompatible,
    )

    if not body:
        return HTTPStatus.BAD_REQUEST, {"error": "invalid A2A envelope"}
    try:
        task = parse_task_envelope(body)
    except A2aVersionIncompatible as exc:
        return HTTPStatus.GONE, {"error": "version-incompatible", "detail": str(exc)}
    except (ValueError, A2aError) as exc:
        return HTTPStatus.BAD_REQUEST, {"error": "invalid-envelope", "detail": str(exc)}

    try:
        result = server.a2a_adapter.invoke(
            actor={
                "id": handler.headers.get("X-Actor-Id", server.actor.actor_id),
                "capabilities": {
                    "mcp.invoke": True,
                    "a2a.invoke": True,
                    "agent.delegate": False,
                },
            },
            task=task,
        )
    except A2aForbidden:
        return HTTPStatus.FORBIDDEN, {"error": "forbidden"}
    except A2aUnauthorized:
        return HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"}
    except A2aLimitExceeded:
        return HTTPStatus.TOO_MANY_REQUESTS, {"error": "limit-exceeded"}
    except A2aUnsupported:
        return HTTPStatus.NOT_FOUND, {"error": "unsupported"}

    return HTTPStatus.OK, json.loads(serialise_task_result(result))
