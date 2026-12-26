"""FastAPI application: dashboard, zone editor API, CSV, Prometheus."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from taktview.accounts import (
    COOKIE_NAME,
    AccountStore,
    AuthError,
    ensure_initial_admin,
    initial_admin_path,
    purge_expired_initial_admin,
)
from taktview.alerts import AlertDispatcher
from taktview.audit_chain import AuditChain, default_chain_path
from taktview.auth import (
    configured_token,
    cookie_name,
    cookie_secure,
    extract_bearer,
    path_allows_password_change,
    path_is_public,
    token_matches,
)
from taktview.catalog import CatalogError
from taktview.config import (
    AppConfig,
    RecordingConfig,
    RecordingOverride,
    StationConfig,
    default_config_path,
    load_config,
    redact_source,
    save_config,
)
from taktview.dp import (
    DifferentialPrivacy,
    PrivacyAccountant,
    PrivacyBudgetExceeded,
    wrap_private_export,
)
from taktview.empty_zone import EmptyZoneError, validate_station_id
from taktview.metrics import Metrics
from taktview.oee import StationShiftSample, aggregate_shift, compute_availability
from taktview.pipeline import Pipeline
from taktview.privacy import ensure_privacy_mode
from taktview.recording.crypto import RecordingCryptoError
from taktview.recording.paths import RecordingPathError, parse_recording_id
from taktview.recording.service import RecordingService
from taktview.recording.store import RecordingStore
from taktview.sdnotify import notify_ready, notify_stopping
from taktview.secrets import CameraSecrets, compose_source, strip_source_credentials
from taktview.security import (
    CSRF_COOKIE,
    CSRF_HEADER,
    apply_security_headers,
    csrf_required,
    docs_enabled,
    validate_camera_source,
)
from taktview.setup_flow import probe_usb_cameras, test_source
from taktview.shift_report import dwell_summary, shift_report_csv, shift_report_html
from taktview.storage import EventStore
from taktview.timeline import build_timeline

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
DP_BYPASS_PATHS = {
    "/api/shift-report.csv",
    "/api/shift-report.html",
    "/api/dwell",
    "/api/events",
    "/api/events.csv",
    "/api/spectral-takt",
    "/api/timeline",
    "/metrics",
}


def hmac_compare(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


async def read_upload_limited(upload: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        piece = await upload.read(64 * 1024)
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="upload exceeds size limit")
        chunks.append(piece)
    return b"".join(chunks)


def _validation_detail(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for err in exc.errors():
            loc = ".".join(str(item) for item in err.get("loc", ()))
            msg = err.get("msg", "invalid value")
            parts.append(f"{loc}: {msg}" if loc else str(msg))
        return "; ".join(parts) or "invalid station payload"
    return str(exc)


class StationPayload(BaseModel):
    id: str
    name: str
    camera_id: str
    polygon: list[tuple[float, float]]
    zone_type: str = "workstation"
    present_after_s: float = 2.0
    absent_after_s: float = 60.0
    phone_after_s: float = 12.0
    idle_after_s: float = 90.0
    motion_threshold: float = 0.02
    alert_cooldown_s: float = 120.0
    operator_label: str = ""
    empty_area_threshold: float = 0.12
    empty_pixel_delta: int = 28
    stack_min_saturation: int = 70
    stack_min_value: int = 70


class ObjectCreate(BaseModel):
    name: str
    station_ids: list[str]
    operator_label: str = ""
    similarity_threshold: float = 0.55
    min_dwell_s: float = 2.0


class SetupTestRequest(BaseModel):
    source: str | int
    username: str = ""
    password: str = ""


class SetupCompleteRequest(BaseModel):
    source: str | int = "synthetic"
    camera_name: str = "Bench camera"
    camera_username: str = ""
    camera_password: str = ""
    stations: list[StationPayload] = Field(default_factory=list)
    operator_label: str = ""


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str
    new_username: str = ""


class StationsUpdate(BaseModel):
    camera_id: str
    stations: list[StationPayload] = Field(default_factory=list)


class RecordingSettingsUpdate(BaseModel):
    recording: RecordingConfig
    cameras: dict[str, RecordingOverride | None] = Field(default_factory=dict)
    stations: dict[str, RecordingOverride | None] = Field(default_factory=dict)


def create_app(
    config: AppConfig | None = None,
    config_path: str | Path | None = None,
    pipeline: Pipeline | None = None,
    autostart: bool = True,
) -> FastAPI:
    resolved_path = Path(config_path) if config_path is not None else default_config_path()
    app_config = config or load_config(resolved_path)
    ensure_privacy_mode(app_config.privacy_mode)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        os.umask(0o077)
        configured_token()
        store = EventStore(app_config.database_path)
        accounts = AccountStore(app_config.database_path)
        data_dir = Path(app_config.database_path).parent
        ensure_initial_admin(accounts, data_dir)
        purge_expired_initial_admin(initial_admin_path(data_dir))
        secrets = CameraSecrets(data_dir / "camera-secrets.json")
        metrics = Metrics()
        alerts = AlertDispatcher(app_config.alerts, clock=time.monotonic)
        recording_store = RecordingStore(app_config.database_path)
        recording = RecordingService(app_config, recording_store, metrics, autostart=autostart)
        dp_cfg = app_config.differential_privacy
        query_slots = max(1, int(round(dp_cfg.budget_epsilon / dp_cfg.epsilon)))
        accountant = PrivacyAccountant(
            epsilon=dp_cfg.budget_epsilon,
            delta=(dp_cfg.delta * query_slots) if dp_cfg.mechanism == "gaussian" else 0.0,
        )
        restored = store.load_accountant()
        if restored is not None:
            accountant.restore(restored[0], restored[1])
        dp_engine = DifferentialPrivacy(
            epsilon=dp_cfg.epsilon,
            delta=dp_cfg.delta if dp_cfg.delta > 0 else 1e-5,
            mechanism=dp_cfg.mechanism,
            duration_sensitivity=dp_cfg.duration_sensitivity,
            seed=dp_cfg.seed,
            accountant=accountant,
        )
        metrics.set_privacy_budget_remaining(accountant.remaining_epsilon())
        audit_path = (
            Path(app_config.audit_chain.path)
            if app_config.audit_chain.path
            else default_chain_path(app_config.database_path)
        )
        if not audit_path.is_absolute():
            audit_path = Path(app_config.database_path).expanduser().resolve().parent / audit_path
        audit_chain = AuditChain(audit_path)
        metrics.set_audit_chain_length(len(audit_chain))
        runtime = pipeline or Pipeline(
            app_config,
            store,
            metrics,
            alerts,
            config_path=str(resolved_path),
            recording=recording,
            autostart=autostart,
        )
        if runtime.recording is None:
            runtime.recording = recording
        runtime.secrets = secrets
        runtime.apply_camera_secrets()
        app.state.config = app_config
        app.state.config_path = resolved_path
        app.state.store = store
        app.state.accounts = accounts
        app.state.secrets = secrets
        app.state.data_dir = data_dir
        app.state.metrics = metrics
        app.state.alerts = alerts
        app.state.pipeline = runtime
        app.state.recording = recording
        app.state.recording_store = recording_store
        app.state.dp = dp_engine
        app.state.audit_chain = audit_chain
        notify_ready()
        try:
            yield
        finally:
            notify_stopping()
            runtime.stop()
            recording_store.close()
            store.close()
            accounts.close()
            alerts.close()

    enable_docs = docs_enabled()
    app = FastAPI(
        title="Taktview",
        version="0.6.0",
        lifespan=lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
    )
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.middleware("http")
    async def require_login(request: Request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path
        if path.startswith("/api/v1/"):
            rewritten = "/api/" + path[len("/api/v1/") :]
            request.scope["path"] = rewritten
            path = rewritten
        raw_path = str(request.scope.get("path", path))
        cache = not path.startswith("/static/")
        if "//" in raw_path or "\\" in raw_path:
            response = JSONResponse(status_code=401, content={"detail": "Please log in."})
            return apply_security_headers(response, cache=True)
        if path_is_public(path):
            response = await call_next(request)
            return apply_security_headers(response, cache=cache)
        accounts: AccountStore = request.app.state.accounts
        bearer = extract_bearer(request.headers.get("authorization"))
        api_token = configured_token()
        bearer_ok = bool(api_token) and token_matches(bearer, api_token)
        session_token = request.cookies.get(cookie_name()) or request.cookies.get(COOKIE_NAME)
        username = accounts.session_username(session_token)
        if bearer and api_token and not bearer_ok:
            ip = request.client.host if request.client else "unknown"
            try:
                accounts.check_rate_limit(ip, "bearer")
            except Exception:
                limited = JSONResponse(
                    status_code=429,
                    content={"detail": "Too many tries. Wait a minute and try again."},
                )
                return apply_security_headers(limited, cache=True)
            accounts.record_failure(ip, "bearer")
        if not bearer_ok and not username:
            denied: Response
            if path.startswith("/api/") or path in {
                "/metrics",
                "/metrics.json",
                "/docs",
                "/redoc",
                "/openapi.json",
            }:
                denied = JSONResponse(status_code=401, content={"detail": "Please log in."})
            else:
                denied = RedirectResponse("/login", status_code=303)
            return apply_security_headers(denied, cache=True)
        if (
            username
            and accounts.must_change_password(username)
            and not path_allows_password_change(path)
        ):
            blocked: Response
            if path.startswith("/api/") or path in {"/metrics", "/metrics.json"}:
                blocked = JSONResponse(
                    status_code=403,
                    content={"detail": "Please set your own password first."},
                )
            else:
                blocked = RedirectResponse("/change-password", status_code=303)
            return apply_security_headers(blocked, cache=True)
        if csrf_required(request, bearer_ok):
            header = request.headers.get(CSRF_HEADER)
            cookie = request.cookies.get(CSRF_COOKIE)
            header_ok = (
                isinstance(header, str) and isinstance(cookie, str) and hmac_compare(header, cookie)
            )
            if not accounts.csrf_matches(session_token, header) or not header_ok:
                response = JSONResponse(
                    status_code=403, content={"detail": "Missing or invalid CSRF token."}
                )
                return apply_security_headers(response, cache=True)
        request.state.username = username
        runtime = getattr(request.app.state, "pipeline", None)
        if (
            runtime is not None
            and runtime.config.differential_privacy.enabled
            and path in DP_BYPASS_PATHS
        ):
            blocked = JSONResponse(
                status_code=403,
                content={
                    "detail": "This endpoint is closed while differential privacy is enabled."
                },
            )
            return apply_security_headers(blocked, cache=True)
        response = await call_next(request)
        return apply_security_headers(response, cache=cache)

    def _set_session_cookie(response: Response, request: Request, token: str, csrf: str) -> None:
        secure = cookie_secure(request.url.scheme, request.headers.get("x-forwarded-proto"))
        response.set_cookie(
            cookie_name(),
            token,
            httponly=True,
            samesite="lax",
            secure=secure,
            max_age=12 * 60 * 60,
        )
        response.set_cookie(
            CSRF_COOKIE,
            csrf,
            httponly=False,
            samesite="lax",
            secure=secure,
            max_age=12 * 60 * 60,
        )

    @app.get("/login", response_class=HTMLResponse)
    def login_page() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "login.html").read_text(encoding="utf-8"))

    @app.get("/change-password", response_class=HTMLResponse)
    def change_password_page() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "change-password.html").read_text(encoding="utf-8"))

    @app.get("/api/auth/status")
    def auth_status(request: Request) -> dict[str, Any]:
        accounts: AccountStore = request.app.state.accounts
        username = accounts.session_username(
            request.cookies.get(cookie_name()) or request.cookies.get(COOKIE_NAME)
        )
        return {
            "authenticated": bool(username),
            "must_change_password": bool(username and accounts.must_change_password(username)),
        }

    @app.post("/api/auth/login")
    def auth_login(payload: LoginRequest, request: Request) -> JSONResponse:
        accounts: AccountStore = request.app.state.accounts
        ip = request.client.host if request.client else "unknown"
        try:
            accounts.check_rate_limit(ip, payload.username)
        except AuthError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        if not accounts.authenticate(payload.username, payload.password):
            accounts.record_failure(ip, payload.username)
            raise HTTPException(status_code=401, detail="Invalid username or password")
        accounts.clear_failures(ip, payload.username)
        token, csrf = accounts.create_session(payload.username)
        initial = initial_admin_path(request.app.state.data_dir)
        if initial.exists():
            initial.unlink()
        body = {
            "ok": True,
            "must_change_password": accounts.must_change_password(payload.username),
        }
        response = JSONResponse(body)
        _set_session_cookie(response, request, token, csrf)
        return response

    @app.post("/api/auth/change-password")
    def auth_change_password(payload: ChangePasswordRequest, request: Request) -> JSONResponse:
        accounts: AccountStore = request.app.state.accounts
        username = accounts.session_username(
            request.cookies.get(cookie_name()) or request.cookies.get(COOKIE_NAME)
        )
        if not username:
            raise HTTPException(status_code=401, detail="Please log in.")
        if payload.new_password != payload.confirm_password:
            raise HTTPException(status_code=422, detail="The new passwords do not match.")
        try:
            renamed = accounts.change_password(
                username,
                payload.current_password,
                payload.new_password,
                payload.new_username or None,
            )
        except AuthError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        initial = initial_admin_path(request.app.state.data_dir)
        if initial.exists():
            initial.unlink()
        token, csrf = accounts.create_session(renamed)
        response = JSONResponse({"ok": True})
        _set_session_cookie(response, request, token, csrf)
        return response

    @app.post("/api/auth/logout")
    def auth_logout(request: Request) -> JSONResponse:
        accounts: AccountStore = request.app.state.accounts
        accounts.revoke_session(
            request.cookies.get(cookie_name()) or request.cookies.get(COOKIE_NAME)
        )
        response = JSONResponse({"ok": True})
        response.delete_cookie(cookie_name())
        response.delete_cookie(COOKIE_NAME)
        response.delete_cookie(CSRF_COOKIE)
        return response

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/status")
    def status(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = request.app.state.pipeline.health_payload()
        payload["setup_complete"] = request.app.state.pipeline.config.setup_complete
        return payload

    @app.get("/api/stations")
    def stations(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        statuses = runtime.station_statuses()
        summary = request.app.state.store.summary([s.station_id for s in statuses])
        return {
            "privacy_mode": runtime.config.privacy_mode,
            "stations": [status.__dict__ for status in statuses],
            "summary": _maybe_private(request, summary, chain=False),
        }

    @app.get("/api/events")
    def events(request: Request, limit: int = 100) -> dict[str, Any]:
        limit = max(1, min(limit, 1000))
        return {"events": request.app.state.store.recent(limit)}

    @app.get("/api/events.csv")
    def events_csv(request: Request) -> Response:
        return StreamingResponse(
            request.app.state.store.iter_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=taktview-events.csv"},
        )

    def _maybe_private(request: Request, payload: dict[str, Any], *, chain: bool) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        enabled = runtime.config.differential_privacy.enabled
        engine: DifferentialPrivacy = request.app.state.dp
        try:
            body = wrap_private_export(payload, engine, enabled=enabled)
        except PrivacyBudgetExceeded as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        if engine.accountant is not None:
            request.app.state.metrics.set_privacy_budget_remaining(
                engine.accountant.remaining_epsilon()
            )
            request.app.state.store.save_accountant(
                engine.accountant.spent_epsilon, engine.accountant.spent_delta
            )
        if chain and runtime.config.audit_chain.enabled:
            record = request.app.state.audit_chain.append_batch(body, kind="aggregates")
            request.app.state.metrics.set_audit_chain_length(len(request.app.state.audit_chain))
            body = dict(body)
            body["audit"] = {
                "index": record.index,
                "record_hash": record.record_hash,
                "merkle_root": record.merkle_root,
                "algorithm": record.algorithm,
            }
        return body

    @app.get("/api/summary")
    def summary(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = request.app.state.store.summary()
        return _maybe_private(request, payload, chain=False)

    @app.get("/api/export/aggregates")
    def export_aggregates(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        payload = {
            "summary": request.app.state.store.summary(),
            "dwell": dwell_summary(request.app.state.store),
            "spectral_takt": runtime.spectral_payload(),
        }
        return _maybe_private(request, payload, chain=True)

    @app.get("/api/spectral-takt")
    def spectral_takt(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        return runtime.spectral_payload()

    @app.get("/api/telemetry")
    def telemetry(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        chain: AuditChain = request.app.state.audit_chain
        engine: DifferentialPrivacy = request.app.state.dp
        verified = chain.verify()
        return {
            "privacy_mode": runtime.config.privacy_mode,
            "recording_enabled": runtime.config.recording.enabled,
            "frames_on_disk": False,
            "frames_in_ram": runtime.health_payload().get("frames_in_ram", {}),
            "spectral_takt": runtime.spectral_payload(),
            "differential_privacy": {
                "enabled": runtime.config.differential_privacy.enabled,
                "mechanism": engine.mechanism,
                "epsilon": engine.epsilon,
                "delta": engine.delta,
                "remaining_epsilon": (
                    None if engine.accountant is None else engine.accountant.remaining_epsilon()
                ),
            },
            "audit_chain": verified.to_dict(),
            "edge": {
                "ring_buffer_frames": runtime.config.edge.ring_buffer_frames,
                "debug_preview_blur": runtime.config.edge.debug_preview_blur,
            },
        }

    @app.get("/metrics.json")
    def metrics_json(request: Request) -> dict[str, Any]:
        return telemetry(request)

    @app.get("/api/dwell")
    def dwell_status(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        statuses = [
            status.__dict__
            for status in runtime.station_statuses()
            if status.zone_type == "dwell_zone"
        ]
        return {"stations": statuses, "summary": dwell_summary(request.app.state.store)}

    @app.get("/api/shift-report")
    def shift_report(request: Request) -> dict[str, Any]:
        return _maybe_private(request, dwell_summary(request.app.state.store), chain=False)

    @app.get("/api/shift-report.csv")
    def shift_report_csv_route(request: Request) -> Response:
        body = shift_report_csv(request.app.state.store)
        return Response(
            content=body,
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=taktview-shift-report.csv"},
        )

    @app.get("/api/shift-report.html")
    def shift_report_html_route(request: Request) -> HTMLResponse:
        return HTMLResponse(shift_report_html(request.app.state.store))

    @app.get("/api/stack-lights")
    def stack_lights(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        stations = [
            status.__dict__
            for status in runtime.station_statuses()
            if status.zone_type == "stack_light"
        ]
        return {"stations": stations}

    @app.get("/api/empty-zones")
    def empty_zones(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        stations = []
        for status in runtime.station_statuses():
            if status.zone_type != "empty_zone":
                continue
            payload = dict(status.__dict__)
            payload.update(runtime.empty_store.metadata(status.station_id))
            stations.append(payload)
        return {"stations": stations}

    def _empty_station_id(raw: str) -> str:
        try:
            return validate_station_id(raw)
        except EmptyZoneError as exc:
            raise HTTPException(status_code=404, detail="empty zone not found") from exc

    @app.get("/api/stations/{station_id}/empty-reference")
    def get_empty_reference(station_id: str, request: Request) -> dict[str, Any]:
        sid = _empty_station_id(station_id)
        runtime: Pipeline = request.app.state.pipeline
        station = next((item for item in runtime.config.stations if item.id == sid), None)
        if station is None or station.zone_type != "empty_zone":
            raise HTTPException(status_code=404, detail="empty zone not found")
        return runtime.empty_store.metadata(sid)

    @app.post("/api/stations/{station_id}/empty-reference")
    def capture_empty_reference(station_id: str, request: Request) -> dict[str, Any]:
        sid = _empty_station_id(station_id)
        runtime: Pipeline = request.app.state.pipeline
        try:
            return runtime.capture_empty_reference(sid)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="empty zone not found") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except EmptyZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/stations/{station_id}/empty-reference/upload")
    async def upload_empty_reference(
        station_id: str,
        request: Request,
        file: Annotated[UploadFile, File()],
    ) -> dict[str, Any]:
        sid = _empty_station_id(station_id)
        runtime: Pipeline = request.app.state.pipeline
        station = next((item for item in runtime.config.stations if item.id == sid), None)
        if station is None or station.zone_type != "empty_zone":
            raise HTTPException(status_code=404, detail="empty zone not found")
        payload = await read_upload_limited(file, runtime.empty_store.max_upload_bytes)
        try:
            polygon = [(float(x), float(y)) for x, y in station.polygon]
            runtime.empty_store.save_upload_cropped(
                sid, payload, file.content_type, file.filename or "", polygon
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        tracker = runtime.empty_zones.get(sid)
        if tracker is not None:
            tracker.has_reference = True
            if tracker.state == "unset":
                tracker.state = "clear"
        return runtime.empty_store.metadata(sid)

    @app.get("/api/timeline")
    def timeline(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        names = {station.id: station.name for station in runtime.config.stations}
        return build_timeline(request.app.state.store, runtime.station_statuses(), names)

    @app.get("/api/config")
    def get_config(request: Request) -> dict[str, Any]:
        cfg: AppConfig = request.app.state.pipeline.config
        payload = cfg.model_dump(mode="json")
        for camera in payload.get("cameras", []):
            camera["source"] = redact_source(strip_source_credentials(camera.get("source", "")))
        return payload

    @app.get("/api/cameras/{camera_id}/snapshot")
    def snapshot(camera_id: str, request: Request) -> Response:
        runtime: Pipeline = request.app.state.pipeline
        if camera_id not in {camera.id for camera in runtime.config.cameras}:
            raise HTTPException(status_code=404, detail="unknown camera")
        jpeg = runtime.snapshot_jpeg(camera_id)
        if jpeg is None:
            raise HTTPException(status_code=404, detail="no frame in RAM for this camera yet")
        return Response(
            content=jpeg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    @app.get("/api/cameras/{camera_id}/detections")
    def detections(camera_id: str, request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        if camera_id not in {camera.id for camera in runtime.config.cameras}:
            raise HTTPException(status_code=404, detail="unknown camera")
        dets = runtime.latest_detections(camera_id)
        return {
            "detections": [
                {"label": d.label, "confidence": d.confidence, "bbox": list(d.bbox)} for d in dets
            ]
        }

    @app.put("/api/stations")
    def save_stations(payload: StationsUpdate, request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        cfg: AppConfig = runtime.config
        camera_ids = {c.id for c in cfg.cameras}
        if payload.camera_id not in camera_ids:
            raise HTTPException(status_code=404, detail="unknown camera")
        kept = [s for s in cfg.stations if s.camera_id != payload.camera_id]
        try:
            new_stations = [
                StationConfig.model_validate(item.model_dump()) for item in payload.stations
            ]
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
        for station in new_stations:
            if station.camera_id != payload.camera_id:
                raise HTTPException(status_code=422, detail="station camera_id mismatch")
        previous = {station.id: station for station in cfg.stations}
        merged_stations = []
        for station in new_stations:
            prior = previous.get(station.id)
            if prior is not None and station.recording is None:
                station = station.model_copy(update={"recording": prior.recording})
            merged_stations.append(station)
        merged = kept + merged_stations
        try:
            updated = cfg.model_copy(update={"stations": merged})
            AppConfig.model_validate(updated.model_dump())
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
        runtime.config = updated
        runtime.replace_stations(merged)
        path: Path = request.app.state.config_path
        save_config(updated, path)
        request.app.state.config = updated
        return {"ok": True, "stations": [s.model_dump(mode="json") for s in merged]}

    def _recording(request: Request) -> RecordingService:
        service: RecordingService = request.app.state.recording
        return service

    def _actor(request: Request) -> str:
        username = getattr(request.state, "username", None)
        return str(username) if username else "token"

    def _recording_id(raw: str) -> int:
        try:
            return parse_recording_id(raw)
        except RecordingPathError as exc:
            raise HTTPException(status_code=404, detail="recording not found") from exc

    @app.get("/api/settings")
    def get_settings(request: Request) -> dict[str, Any]:
        return _recording(request).settings_payload()

    @app.get("/api/recordings/settings")
    def get_recording_settings(request: Request) -> dict[str, Any]:
        return _recording(request).settings_payload()

    @app.put("/api/recordings/settings")
    def put_recording_settings(
        payload: RecordingSettingsUpdate, request: Request
    ) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        cfg: AppConfig = runtime.config
        cameras = []
        for camera in cfg.cameras:
            override = payload.cameras.get(camera.id, camera.recording)
            cameras.append(camera.model_copy(update={"recording": override}))
        stations = []
        for station in cfg.stations:
            override = payload.stations.get(station.id, station.recording)
            stations.append(station.model_copy(update={"recording": override}))
        try:
            updated = cfg.model_copy(
                update={
                    "recording": payload.recording,
                    "cameras": cameras,
                    "stations": stations,
                }
            )
            AppConfig.model_validate(updated.model_dump())
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
        runtime.apply_config(updated)
        path: Path = request.app.state.config_path
        save_config(updated, path)
        request.app.state.config = updated
        service = _recording(request)
        service.apply_config(updated)
        service.store.audit(
            "config-change",
            actor=_actor(request),
            detail=(
                f"enabled={updated.recording.enabled} mode={updated.recording.mode} "
                f"encrypted={updated.recording.encryption.enabled}"
            ),
        )
        return service.settings_payload()

    @app.put("/api/settings")
    def put_settings(payload: RecordingSettingsUpdate, request: Request) -> dict[str, Any]:
        return put_recording_settings(payload, request)

    @app.get("/api/recordings")
    def list_recordings(
        request: Request,
        station: str | None = None,
        mode: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        if mode is not None and mode not in {"off", "event", "continuous"}:
            raise HTTPException(status_code=422, detail="invalid recording mode")
        return _recording(request).list_recordings(
            station_id=station,
            mode=mode,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        )

    def _stream_recording(recording_id: str, request: Request, download: bool) -> Response:
        service = _recording(request)
        rec_id = _recording_id(recording_id)
        try:
            row, chunks = service.iter_plaintext(rec_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="recording not found") from exc
        except (RecordingPathError, RecordingCryptoError) as exc:
            raise HTTPException(status_code=404, detail="recording not found") from exc
        filename = Path(str(row["filename"])).name.replace(".tktv.enc", ".mp4")
        service.store.audit(
            "download" if download else "stream",
            actor=_actor(request),
            recording_id=rec_id,
            detail=filename,
        )
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        else:
            headers["Content-Disposition"] = f'inline; filename="{filename}"'
        return StreamingResponse(chunks, media_type="video/mp4", headers=headers)

    @app.get("/api/recordings/{recording_id}/stream")
    def stream_recording(recording_id: str, request: Request) -> Response:
        return _stream_recording(recording_id, request, download=False)

    @app.get("/api/recordings/{recording_id}/download")
    def download_recording(recording_id: str, request: Request) -> Response:
        return _stream_recording(recording_id, request, download=True)

    @app.delete("/api/recordings/{recording_id}")
    def delete_recording(recording_id: str, request: Request) -> dict[str, Any]:
        rec_id = _recording_id(recording_id)
        try:
            deleted = _recording(request).delete(rec_id, actor=_actor(request))
        except RecordingPathError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="recording not found")
        return {"ok": True}

    @app.get("/api/objects")
    def list_objects(request: Request) -> dict[str, Any]:
        catalog = request.app.state.pipeline.catalog
        return {"objects": [item.to_dict() for item in catalog.list_profiles()]}

    @app.post("/api/objects")
    def create_object(payload: ObjectCreate, request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        known = {station.id for station in runtime.config.stations}
        unknown = [sid for sid in payload.station_ids if sid not in known]
        if unknown:
            raise HTTPException(
                status_code=422, detail=f"unknown station ids: {', '.join(unknown)}"
            )
        try:
            profile = runtime.catalog.create(
                payload.name,
                payload.station_ids,
                payload.operator_label,
                payload.similarity_threshold,
                payload.min_dwell_s,
            )
        except CatalogError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return profile.to_dict()

    @app.delete("/api/objects/{object_id}")
    def delete_object(object_id: str, request: Request) -> dict[str, Any]:
        try:
            request.app.state.pipeline.catalog.delete(object_id)
        except CatalogError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/objects/{object_id}/references")
    async def upload_references(
        object_id: str,
        request: Request,
        files: Annotated[list[UploadFile], File()],
    ) -> dict[str, Any]:
        catalog = request.app.state.pipeline.catalog
        if not files:
            raise HTTPException(status_code=422, detail="upload at least one object photo")
        try:
            profile = catalog.get(object_id)
            for upload in files:
                payload = await read_upload_limited(upload, catalog.max_upload_bytes)
                profile = catalog.add_reference(
                    object_id, payload, upload.content_type, upload.filename or ""
                )
        except CatalogError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        result: dict[str, Any] = profile.to_dict()
        return result

    @app.get("/api/object-counts")
    def object_counts(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = request.app.state.store.count_totals()
        return payload

    @app.get("/api/object-counts.csv")
    def object_counts_csv(request: Request) -> Response:
        body = request.app.state.store.counts_csv_text()
        return Response(
            content=body,
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=taktview-object-counts.csv"},
        )

    @app.get("/api/setup/status")
    def setup_status(request: Request) -> dict[str, Any]:
        cfg: AppConfig = request.app.state.pipeline.config
        camera = cfg.cameras[0]
        return {
            "setup_complete": cfg.setup_complete,
            "privacy_mode": cfg.privacy_mode,
            "camera": {
                "id": camera.id,
                "name": camera.name,
                "source": redact_source(strip_source_credentials(camera.source)),
            },
            "stations": [station.model_dump(mode="json") for station in cfg.stations],
        }

    @app.get("/api/setup/cameras")
    def setup_cameras() -> dict[str, Any]:
        cameras = probe_usb_cameras()
        if not cameras:
            return {
                "cameras": [],
                "message": "No USB camera found. You can use the built-in demo or an IP camera.",
            }
        return {"cameras": cameras, "message": f"Found {len(cameras)} USB camera(s)."}

    @app.post("/api/setup/test-source")
    def setup_test_source(payload: SetupTestRequest, request: Request) -> dict[str, Any]:
        if isinstance(payload.source, str) and not payload.source.strip():
            raise HTTPException(
                status_code=422, detail="Please choose a camera or type a camera address."
            )
        source = payload.source
        data_dir = request.app.state.data_dir
        try:
            checked = validate_camera_source(source, data_dir)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if payload.username and isinstance(checked, str):
            checked = compose_source(checked, payload.username, payload.password)
        result = test_source(checked, data_dir)
        if isinstance(result.get("message"), str) and "://" in result["message"]:
            result["message"] = redact_source(result["message"])
        return result

    @app.post("/api/setup/complete")
    def setup_complete(payload: SetupCompleteRequest, request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        cfg = runtime.config
        try:
            checked = validate_camera_source(payload.source, request.app.state.data_dir)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        clean_source = strip_source_credentials(checked)
        camera = cfg.cameras[0].model_copy(
            update={"source": clean_source, "name": payload.camera_name.strip() or "Bench camera"}
        )
        if payload.camera_username:
            request.app.state.secrets.save(
                camera.id, payload.camera_username, payload.camera_password
            )
        stations = cfg.stations
        if payload.stations:
            try:
                stations = [
                    StationConfig.model_validate(item.model_dump()) for item in payload.stations
                ]
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
        if payload.operator_label:
            stations = [
                station.model_copy(update={"operator_label": payload.operator_label})
                for station in stations
            ]
        source_text = str(clean_source).strip().lower()
        detector = cfg.detector
        counter = cfg.object_counter
        if source_text in {"synthetic", "demo"}:
            detector = detector.model_copy(update={"backend": "mock"})
            counter = counter.model_copy(update={"backend": "mock"})
        else:
            if detector.backend == "mock":
                detector = detector.model_copy(update={"backend": "motion"})
            if counter.backend == "mock":
                counter = counter.model_copy(update={"backend": "opencv"})
        try:
            updated = cfg.model_copy(
                update={
                    "cameras": [camera],
                    "stations": stations,
                    "setup_complete": True,
                    "detector": detector,
                    "object_counter": counter,
                }
            )
            AppConfig.model_validate(updated.model_dump())
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
        runtime.secrets = request.app.state.secrets
        runtime.apply_config(updated)
        runtime.apply_camera_secrets()
        path: Path = request.app.state.config_path
        save_config(updated, path)
        request.app.state.config = updated
        return {"ok": True, "setup_complete": True}

    @app.get("/metrics")
    def metrics(request: Request) -> Response:
        body = request.app.state.metrics.render()
        return Response(content=body, media_type="text/plain; version=0.0.4")

    @app.get("/api/oee")
    def oee_shift(request: Request, shift_id: str | None = None) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        windows = runtime.config.shifts.windows
        chosen = None
        if shift_id:
            chosen = next((item for item in windows if item.id == shift_id), None)
            if chosen is None and windows:
                raise HTTPException(status_code=404, detail="unknown shift_id")
        elif windows:
            chosen = windows[0]
        resolved_shift = chosen.id if chosen is not None else (shift_id or "shift-current")
        planned = chosen.planned_production_seconds if chosen is not None else 28800.0
        summary = request.app.state.store.summary()
        stations = []
        samples = []
        for row in summary.get("stations", []):
            active = float(row.get("active_s", 0.0))
            observed = float(row.get("observed_s", 0.0))
            downtime = max(0.0, observed - active)
            sample = StationShiftSample(
                station_id=str(row["station_id"]),
                shift_id=resolved_shift,
                planned_production_seconds=planned,
                downtime_seconds=min(planned, downtime),
                unplanned_stop_seconds=min(planned, float(row.get("absent_s", 0.0))),
                active_seconds=min(planned, active),
                failure_count=int(row.get("danger_intrusions", 0)),
            )
            report = compute_availability(sample)
            samples.append(sample)
            stations.append(
                {
                    "schema_version": "1.0",
                    "station_id": report.station_id,
                    "shift_id": report.shift_id,
                    "planned_production_seconds": report.planned_production_seconds,
                    "downtime_seconds": report.downtime_seconds,
                    "unplanned_stop_seconds": report.unplanned_stop_seconds,
                    "active_seconds": report.active_seconds,
                    "availability": report.availability,
                    "failure_count": report.failure_count,
                    "mtbf_seconds": report.mtbf_seconds,
                    "mttr_seconds": report.mttr_seconds,
                    "source": "taktview",
                }
            )
        rolled = aggregate_shift(samples, resolved_shift) if samples else None
        payload = {
            "schema_version": "1.0",
            "shift_id": resolved_shift,
            "source": "taktview",
            "stations": stations,
            "availability": None if rolled is None else rolled.availability,
        }
        return payload

    @app.get("/api/stream")
    async def live_stream(request: Request) -> StreamingResponse:
        async def events() -> Any:
            while True:
                if await request.is_disconnected():
                    break
                runtime: Pipeline = request.app.state.pipeline
                payload = {
                    "status": runtime.health_payload(),
                    "stations": [item.__dict__ for item in runtime.station_statuses()],
                }
                yield f"data: {json.dumps(payload, default=str)}\n\n"
                await asyncio.sleep(1.0)

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/api/sku-vectors")
    def list_sku_vectors(request: Request) -> dict[str, Any]:
        catalog = request.app.state.pipeline.catalog
        return {
            "skus": [
                {"id": profile.id, "name": profile.name, "vectors": profile.reference_count}
                for profile in catalog.list_profiles()
            ]
        }

    @app.delete("/api/sku-vectors/{object_id}")
    def delete_sku_vector(object_id: str, request: Request) -> dict[str, Any]:
        try:
            request.app.state.pipeline.catalog.delete(object_id)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True}

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    return app


def _bootstrap_config() -> tuple[AppConfig, Path]:
    path = default_config_path()
    if not path.exists():
        example = Path("config.example.yaml")
        if example.exists():
            path = example
    return load_config(path), path


_CONFIG, _CONFIG_PATH = (
    _bootstrap_config() if os.environ.get("TAKTVIEW_SKIP_BOOTSTRAP") != "1" else (None, None)
)
app = create_app(_CONFIG, _CONFIG_PATH) if _CONFIG is not None else FastAPI()
