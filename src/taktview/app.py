"""FastAPI application: dashboard, zone editor API, CSV, Prometheus."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from taktview.alerts import AlertDispatcher
from taktview.config import AppConfig, StationConfig, default_config_path, load_config, save_config
from taktview.metrics import Metrics
from taktview.pipeline import Pipeline
from taktview.privacy import ensure_privacy_mode
from taktview.storage import EventStore

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


class StationPayload(BaseModel):
    id: str
    name: str
    camera_id: str
    polygon: list[tuple[float, float]]
    present_after_s: float = 2.0
    absent_after_s: float = 60.0
    phone_after_s: float = 12.0
    idle_after_s: float = 90.0
    motion_threshold: float = 0.02
    alert_cooldown_s: float = 120.0


class StationsUpdate(BaseModel):
    camera_id: str
    stations: list[StationPayload] = Field(default_factory=list)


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
        store = EventStore(app_config.database_path)
        metrics = Metrics()
        alerts = AlertDispatcher(app_config.alerts, clock=time.monotonic)
        runtime = pipeline or Pipeline(
            app_config,
            store,
            metrics,
            alerts,
            config_path=str(resolved_path),
            autostart=autostart,
        )
        app.state.config = app_config
        app.state.config_path = resolved_path
        app.state.store = store
        app.state.metrics = metrics
        app.state.alerts = alerts
        app.state.pipeline = runtime
        try:
            yield
        finally:
            runtime.stop()
            store.close()

    app = FastAPI(title="Taktview", version="0.1.0", lifespan=lifespan)
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html)

    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = request.app.state.pipeline.health_payload()
        return payload

    @app.get("/api/stations")
    def stations(request: Request) -> dict[str, Any]:
        runtime: Pipeline = request.app.state.pipeline
        statuses = runtime.station_statuses()
        return {
            "privacy_mode": runtime.config.privacy_mode,
            "stations": [status.__dict__ for status in statuses],
            "summary": request.app.state.store.summary([s.station_id for s in statuses]),
        }

    @app.get("/api/events")
    def events(request: Request, limit: int = 100) -> dict[str, Any]:
        limit = max(1, min(limit, 1000))
        return {"events": request.app.state.store.recent(limit)}

    @app.get("/api/events.csv")
    def events_csv(request: Request) -> Response:
        body = request.app.state.store.csv_text()
        return Response(
            content=body,
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=taktview-events.csv"},
        )

    @app.get("/api/summary")
    def summary(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = request.app.state.store.summary()
        return payload

    @app.get("/api/config")
    def get_config(request: Request) -> dict[str, Any]:
        cfg: AppConfig = request.app.state.pipeline.config
        return cfg.model_dump(mode="json")

    @app.get("/api/cameras/{camera_id}/snapshot")
    def snapshot(camera_id: str, request: Request) -> Response:
        runtime: Pipeline = request.app.state.pipeline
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
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        for station in new_stations:
            if station.camera_id != payload.camera_id:
                raise HTTPException(status_code=422, detail="station camera_id mismatch")
        merged = kept + new_stations
        try:
            updated = cfg.model_copy(update={"stations": merged})
            AppConfig.model_validate(updated.model_dump())
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        runtime.config = updated
        runtime.replace_stations(merged)
        path: Path = request.app.state.config_path
        save_config(updated, path)
        request.app.state.config = updated
        return {"ok": True, "stations": [s.model_dump(mode="json") for s in merged]}

    @app.get("/metrics")
    def metrics(request: Request) -> Response:
        body = request.app.state.metrics.render()
        return Response(content=body, media_type="text/plain; version=0.0.4")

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
