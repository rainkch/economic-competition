"""API Gateway (port 8000): JWT Auth, RBAC Data Permissions, Proxy-Aware Global Rate Limiting, L1/Redis L2 Cache, Full Microservice RPC, REST + GraphQL + WebSocket + SPA."""
from __future__ import annotations

import asyncio
from functools import lru_cache
import gzip
import hashlib
from contextlib import asynccontextmanager, suppress
import json
import os
import re
import time
from typing import Any, Dict, List, Literal, Optional

import httpx
import strawberry
from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send
from strawberry.extensions.parser_cache import ParserCache
from strawberry.extensions.validation_cache import ValidationCache
from strawberry.fastapi import GraphQLRouter

from pipeline import quadrant_state as q
from pipeline.database import DB_PATH, PROJECT_ROOT, get_connection, init_database, verify_password
from pipeline.external_opensource import fetch_external_alt_data, fetch_live_cls_corpus
from services.alert_service import main as alert_svc
from services.common.ashare_live import fetch_ashare_intraday, fetch_ashare_quotes
from services.common.realtime_engine import stream_engine
from services.common.security import (
    DATA_PERMISSION_MATRIX,
    LocalTTLCache,
    SlidingWindowRateLimiter,
    create_access_token,
    extract_client_ip,
    require_admin,
    require_auth,
    resolve_data_role,
)
from services.common.storage_adapters import is_docker_mode, mysql_query_all, probe_middleware_status
from services.data_service import main as data_svc
from services.feature_service import main as feature_svc

STORAGE_MODE = os.getenv("STORAGE_MODE", "local")
DATA_SERVICE_URL = os.getenv("DATA_SERVICE_URL", "")
FEATURE_SERVICE_URL = os.getenv("FEATURE_SERVICE_URL", "")
ALERT_SERVICE_URL = os.getenv("ALERT_SERVICE_URL", "")
READ_REPLICA = os.getenv("API_GATEWAY_READ_REPLICA") == "1"
STREAM_WRITE = [Depends(require_admin)]
RATE_LIMIT_PER_MIN = int(os.getenv("API_RATE_LIMIT_PER_MIN", "6000"))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize schema on cold start & pre-warm L1/JSON cache across high-traffic endpoints."""
    global _rpc_client
    kafka_task = None
    _rpc_client = httpx.AsyncClient(timeout=8.0, limits=httpx.Limits(max_connections=150, max_keepalive_connections=48))
    try:
        if not READ_REPLICA:
            init_database(DB_PATH)
        warm_targets = [
            ("data:overview", data_svc.dataset_overview, 120.0),
            ("data:assets:None", lambda: data_svc.list_assets(None), 120.0),
            ("data:series:000300.SH:None:None:500", lambda: data_svc.get_asset_series("000300.SH", None, None, 500), 120.0),
            ("data:series:000300.SH:None:None:1500", lambda: data_svc.get_asset_series("000300.SH", None, None, 1500), 120.0),
            ("data:derived:sheets", data_svc.list_derived_sheets, 180.0),
            ("data:cal:None:None:None:50", lambda: data_svc.query_macro_calendar(None, None, None, 50), 120.0),
            ("data:cal:None:None:None:80", lambda: data_svc.query_macro_calendar(None, None, None, 80), 120.0),
            ("data:cal:None:None:None:100", lambda: data_svc.query_macro_calendar(None, None, None, 100), 120.0),
            ("data:rep:None:None:20", lambda: data_svc.list_reports(None, None, 20), 120.0),
            ("data:rep:None:None:50", lambda: data_svc.list_reports(None, None, 50), 120.0),
            ("data:rep:None:None:80", lambda: data_svc.list_reports(None, None, 80), 120.0),
            ("data:quality", data_svc.get_data_quality, 180.0),
            ("data:lineage", data_svc.get_data_lineage, 180.0),
            ("feat:registry", feature_svc.list_features, 180.0),
            ("feat:versions", feature_svc.list_feature_versions, 180.0),
            ("feat:v2:diagnostics", feature_svc.get_diagnostics, 180.0),
            (f"regime:v2:{q.DEFAULT}:current", lambda: feature_svc.get_current_regime(q.DEFAULT), 60.0),
            (f"regime:v2:{q.DEFAULT}:history:None:None:1500", lambda: feature_svc.get_regime_history(None, None, 1500, q.DEFAULT), 120.0),
            (f"alert:rules:{q.DEFAULT}", lambda: alert_svc.list_rules(q.DEFAULT), 60.0),
            (f"alert:events:{q.DEFAULT}:15", lambda: alert_svc.list_events(15, q.DEFAULT), 30.0),
            (f"alert:events:{q.DEFAULT}:20", lambda: alert_svc.list_events(20, q.DEFAULT), 30.0),
            (f"alert:events:{q.DEFAULT}:50", lambda: alert_svc.list_events(50, q.DEFAULT), 30.0),
        ]
        for k, fn, ttl in warm_targets:
            val = _cached(k, fn, ttl=ttl)
            json_cache.set(k, json.dumps(val, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), ttl=ttl)
    except Exception:
        pass
    try:
        def _invalidate_alerts_cache() -> None:
            cache.invalidate_prefix("alert:")
            json_cache.invalidate_prefix("alert:")

        stream_engine.on_alert_persisted = _invalidate_alerts_cache
        if STORAGE_MODE == "docker" and not READ_REPLICA:
            from services.common.kafka_stream import KafkaStream

            from redis.asyncio import Redis
            from redis.exceptions import RedisError

            hot = Redis(host=os.environ["REDIS_HOST"], port=int(os.getenv("REDIS_PORT", "6379")),
                        password=os.environ["REDIS_PASSWORD"], socket_timeout=0.1, socket_connect_timeout=0.1)
            _app.state.hot = hot

            async def accept_and_cache(row):
                event = await stream_engine.accept_flink(row)
                if event["type"] == "stream_tick":
                    key = f"feature:latest:{event['bar_freq']}:{event['asset_code']}"
                    try:
                        await hot.set(key, json.dumps(event, ensure_ascii=False, allow_nan=False), ex=86400)
                    except (RedisError, ValueError):
                        _metrics["hot_cache_errors"] += 1
                return event

            stream_engine.kafka = KafkaStream(accept_and_cache)
            kafka_task = asyncio.create_task(stream_engine.kafka.run())
        yield
    finally:
        if kafka_task is not None:
            await stream_engine.stop_feed(notify=False)
            kafka_task.cancel()
            with suppress(asyncio.CancelledError):
                await kafka_task
            stream_engine.kafka = None
            await hot.aclose()
        if _rpc_client is not None:
            await _rpc_client.aclose()
            _rpc_client = None


app = FastAPI(
    title="国元-上科大 分布式金融市场状态监控平台 API Gateway",
    description="Unified RESTful + GraphQL + WebSocket Gateway with JWT Auth, RBAC Data Permissions, Global Rate Limiting, and L1/Redis L2 Caching.",
    version="1.3.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

cache = LocalTTLCache(maxsize=1024, default_ttl=60.0)
json_cache = LocalTTLCache(maxsize=1024, default_ttl=120.0, use_redis=False)
_rpc_client: Optional[httpx.AsyncClient] = None
limiter = SlidingWindowRateLimiter(max_requests=RATE_LIMIT_PER_MIN, window_seconds=60)
# The six read workers share their existing aggregate allowance. A keep-alive
# socket can stay on one worker, so per-process buckets alone reject valid bursts.
_READ_LIMIT = RATE_LIMIT_PER_MIN * int(os.getenv("API_READ_WORKERS", "1"))
_SHARED_READ = READ_REPLICA and STORAGE_MODE == "docker"


def _shared_allow(peer: str, budget: int, directory="/dev/shm") -> bool:
    """One exact 60s sliding window per ASGI peer in the Linux read container.

    Slot zero is the cursor. The next slot to overwrite is the oldest accepted
    timestamp. tmpfs is shared by all workers and reclaimed with the container.
    Open per admission so flock also serializes concurrent threads in one worker.
    """
    import fcntl
    import struct

    if budget <= 0:
        return False
    key = hashlib.sha256(peer.encode()).hexdigest()
    path = os.path.join(directory, f"read-{budget}-{key}")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        cursor = int.from_bytes(os.pread(fd, 8, 0), "little") % budget
        offset = (cursor + 1) * 8
        oldest = int.from_bytes(os.pread(fd, 8, offset), "little")
        now = time.monotonic_ns()
        if oldest and now - oldest < 60_000_000_000:
            return False
        os.pwrite(fd, struct.pack("<Q", now), offset)
        os.pwrite(fd, struct.pack("<Q", (cursor + 1) % budget), 0)
        return True
    finally:
        os.close(fd)


def _admit(peer: str):
    if _SHARED_READ:
        try:
            return _shared_allow(peer, _READ_LIMIT), _READ_LIMIT
        except (OSError, ImportError):
            _metrics["quota_fallback_total"] += 1
    return limiter.allow(peer), limiter.max_requests


_metrics = {
    "quota_fallback_total": 0,
    "requests_total": 0,
    "hot_cache_errors": 0,
    "total_latency_ms": 0.0,
    "core_requests": 0,
    "core_latency_ms": 0.0,
    "search_requests": 0,
    "search_latency_ms": 0.0,
    "rate_limited_total": 0,
    "ws_connections": 0,
}


class ResponseTimingAndRateLimitMiddleware:
    """Apply admission control and time HTTP requests including the quota check."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        path = scope["path"]
        limit = limiter.max_requests
        if path.startswith("/api/") or path == "/graphql":
            # Use the ASGI peer. Arbitrary client-supplied forwarding headers cannot reset a quota.
            client_ip = scope["client"][0] if scope.get("client") else "unknown"
            allowed, limit = _admit(client_ip)
            if not allowed:
                _metrics["rate_limited_total"] += 1
                await JSONResponse(
                    {"detail": "请求过于频繁，触发网关滑动窗口限流，请稍后重试"},
                    status_code=429,
                    headers={"X-RateLimit-Limit": str(limit)},
                )(scope, receive, send)
                return

        async def timed_send(message):
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                _metrics["requests_total"] += 1
                _metrics["total_latency_ms"] += elapsed_ms
                if path == "/api/v1/data/sentiment/search":
                    _metrics["search_requests"] += 1
                    _metrics["search_latency_ms"] += elapsed_ms
                elif path.startswith("/api/v1/") and path != "/api/v1/data/external":
                    _metrics["core_requests"] += 1
                    _metrics["core_latency_ms"] += elapsed_ms
                hdrs = MutableHeaders(scope=message)
                hdrs["X-Response-Time-Ms"] = f"{elapsed_ms:.2f}"
                hdrs["X-RateLimit-Limit"] = str(limit)
            await send(message)

        await self.app(scope, receive, timed_send)


app.add_middleware(ResponseTimingAndRateLimitMiddleware)


# ==================== GraphQL Schema (Strawberry) ====================
@strawberry.type
class AssetType:
    asset_code: str
    asset_name: str
    asset_class: str
    field_type: str
    record_count: int


@strawberry.type
class RegimePointType:
    trade_date: str
    regime_id: int
    regime_label: str
    confidence: float
    dataset_split: str


@strawberry.type
class AlertEventType:
    id: int
    rule_code: str
    trade_date: str
    severity: str
    title: str


@strawberry.type
class QueryRoot:
    @strawberry.field
    def assets(self, asset_class: Optional[str] = None) -> List[AssetType]:
        rows = _cached(f"data:assets:{asset_class}", lambda: data_svc.list_assets(asset_class=asset_class), ttl=120.0)
        return [
            AssetType(
                asset_code=r["asset_code"],
                asset_name=r["asset_name"],
                asset_class=r["asset_class"],
                field_type=r["field_type"],
                record_count=int(r["record_count"] or 0),
            )
            for r in rows
        ]

    @strawberry.field
    def current_regime(self, model: Optional[str] = None) -> RegimePointType:
        mode = model or q.DEFAULT
        if mode not in ("2x2", "gmm"):
            raise ValueError("未知状态模型")
        r = _cached(f"regime:v2:{mode}:current", lambda: feature_svc.get_current_regime(mode), ttl=60.0)
        return RegimePointType(
            trade_date=r["trade_date"],
            regime_id=int(r["regime_id"]),
            regime_label=r["regime_label"],
            confidence=float(r["confidence"]),
            dataset_split=r["dataset_split"],
        )

    @strawberry.field
    def recent_alerts(self, limit: int = 10, model: Optional[str] = None) -> List[AlertEventType]:
        mode = model if model in ("2x2", "gmm") else q.DEFAULT
        rows = _cached(f"alert:events:{mode}:{limit}", lambda: alert_svc.list_events(limit=limit, model=mode), ttl=30.0)
        return [
            AlertEventType(
                id=int(r["id"]),
                rule_code=r["rule_code"],
                trade_date=r["trade_date"],
                severity=r["severity"],
                title=r["title"],
            )
            for r in rows
        ]


async def graphql_context():
    return None


graphql_schema = strawberry.Schema(query=QueryRoot, extensions=[ParserCache, ValidationCache])
app.include_router(
    GraphQLRouter(graphql_schema, context_getter=graphql_context),
    prefix="/graphql",
)


# ==================== Auth, RBAC & Data Permissions ====================
class LoginRequest(BaseModel):
    username: str
    password: str


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "api-gateway", "storage_mode": STORAGE_MODE, "read_replica": READ_REPLICA}


@app.get("/metrics")
def get_metrics() -> Dict[str, Any]:
    req_cnt = max(_metrics["requests_total"], 1)
    core_cnt = max(_metrics["core_requests"], 1)
    return {
        "hot_cache_errors": _metrics["hot_cache_errors"],
        "requests_total": _metrics["requests_total"],
        "rate_limited_total": _metrics["rate_limited_total"],
        "rate_limit_per_min": _READ_LIMIT if _SHARED_READ else limiter.max_requests,
        "quota_fallback_total": _metrics["quota_fallback_total"],
        "avg_latency_ms": round(_metrics["core_latency_ms"] / core_cnt, 3) if _metrics["core_requests"] > 0 else round(_metrics["total_latency_ms"] / req_cnt, 3),
        "search_avg_latency_ms": round(_metrics["search_latency_ms"] / max(_metrics["search_requests"], 1), 2) if _metrics["search_requests"] > 0 else 0.0,
        "all_avg_latency_ms": round(_metrics["total_latency_ms"] / req_cnt, 3),
        "ws_connections": _metrics["ws_connections"],
        "l1_cache": cache.stats(),
    }


@app.post("/api/v1/auth/login")
def login(req: LoginRequest) -> Dict[str, Any]:
    uname = req.username.strip()
    user = None
    if is_docker_mode():
        mrows = mysql_query_all(
            "SELECT username, password_hash, role FROM sys_user WHERE username = %s AND is_deleted = 0",
            (uname,),
        )
        if mrows:
            user = mrows[0]
    else:
        init_database(DB_PATH)
        conn = get_connection(DB_PATH)
        try:
            row = conn.execute(
                "SELECT username, password_hash, role FROM sys_user WHERE username = ? AND is_deleted = 0",
                (uname,),
            ).fetchone()
            user = dict(row) if row else None
        finally:
            conn.close()
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    token = create_access_token(user["username"], user["role"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "username": user["username"],
        "role": user["role"],
        "permissions": DATA_PERMISSION_MATRIX.get(user["role"], DATA_PERMISSION_MATRIX["viewer"]),
    }


@app.get("/api/v1/auth/me")
def me(user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    role = user["role"]
    return {
        "username": user["sub"],
        "role": role,
        "permissions": DATA_PERMISSION_MATRIX.get(role, DATA_PERMISSION_MATRIX["viewer"]),
    }


@app.get("/api/v1/auth/permissions")
def get_data_permissions(request: Request, role: str = Depends(resolve_data_role)) -> Dict[str, Any]:
    """Expose active caller RBAC data-permission tier & full 3-role access control matrix."""
    return {
        "effective_role": role,
        "client_ip": extract_client_ip(request),
        "effective_permissions": DATA_PERMISSION_MATRIX[role],
        "matrix": DATA_PERMISSION_MATRIX,
    }


# ==================== Microservice HTTP RPC + Zero-Copy Multi-Level Cache ====================
def _cached(key: str, fn, ttl: float = 30.0):
    hit = cache.get(key)
    if hit is not None:
        return hit
    val = fn()
    cache.set(key, val, ttl=ttl)
    return val


# Only share identical public reads. A cold burst must not fan out into
# dozens of concurrent ClickHouse FINAL scans. Each worker owns one event loop.
_snapshot_locks = {}


async def _rpc_get(service_url, path, params, fallback_fn, cache_key=None, ttl=60.0, request=None):
    if cache_key:
        raw = json_cache.get(cache_key)
        if raw is not None:
            return Response(content=raw, media_type="application/json")
    if request is None and cache_key in {
        "data:overview", "data:assets:None", "feat:v2:diagnostics",
        "regime:v2:2x2:current", "regime:v2:gmm:current",
    }:
        async with _snapshot_locks.setdefault(cache_key, asyncio.Lock()):
            raw = json_cache.get(cache_key)
            if raw is not None:
                return Response(content=raw, media_type="application/json")
            return await _load_get(service_url, path, params, fallback_fn, cache_key, ttl)
    return await _load_get(service_url, path, params, fallback_fn, cache_key, ttl, request)


async def _load_get(
    service_url: str,
    path: str,
    params: Optional[Dict[str, Any]],
    fallback_fn,
    cache_key: Optional[str] = None,
    ttl: float = 60.0,
    request: Request | None = None,
):
    """Forward GET to microservice via HTTP when STORAGE_MODE=docker; run in-process module in local mode.

    Uses a pre-serialized JSON L1 cache and Redis L2 for cacheable reads.
    """
    if cache_key:
        obj_hit = await asyncio.to_thread(cache.get, cache_key) if cache.has_redis else cache.get(cache_key)
        if obj_hit is not None:
            raw = json.dumps(obj_hit, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            json_cache.set(cache_key, raw, ttl=ttl)
            return Response(content=raw, media_type="application/json")

    if STORAGE_MODE == "docker" and service_url:
        try:
            clean_params = {k: v for k, v in (params or {}).items() if v is not None}
            client = _rpc_client or httpx.AsyncClient(timeout=8.0)
            r = await client.get(f"{service_url}{path}", params=clean_params, headers=_auth_headers(request))
            if _rpc_client is None:
                await client.aclose()
            if r.status_code == 200:
                raw = r.content
                if cache_key:
                    json_cache.set(cache_key, raw, ttl=ttl)
                    if cache.has_redis:
                        await asyncio.to_thread(cache.set, cache_key, r.json(), ttl=ttl)
                    else:
                        cache.set(cache_key, r.json(), ttl=ttl)
                return Response(content=raw, media_type="application/json")
            if r.status_code in (400, 401, 403, 404, 422, 503):
                return Response(content=r.content, status_code=r.status_code, media_type="application/json")
        except Exception:
            pass

    val = await asyncio.to_thread(fallback_fn)
    raw = json.dumps(val, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if cache_key:
        if cache.has_redis:
            await asyncio.to_thread(cache.set, cache_key, val, ttl=ttl)
        else:
            cache.set(cache_key, val, ttl=ttl)
        json_cache.set(cache_key, raw, ttl=ttl)
    return Response(content=raw, media_type="application/json")


def _auth_headers(request: Request | None):
    if request and (token := request.headers.get("authorization")):
        return {"Authorization": token}
    return {}


async def _rpc_mutate(method: str, service_url: str, path: str, payload: Optional[Dict[str, Any]], fallback_fn, *, request: Request | None = None):
    """Forward POST/DELETE mutations to target microservice in docker mode, falling back cleanly in local mode."""
    if STORAGE_MODE == "docker" and service_url:
        try:
            client = _rpc_client or httpx.AsyncClient(timeout=8.0)
            r = await client.request(method, f"{service_url}{path}", json=payload, headers=_auth_headers(request))
            if _rpc_client is None:
                await client.aclose()
            if r.status_code < 500:
                return Response(content=r.content, status_code=r.status_code, media_type="application/json")
            raise HTTPException(502, "上游写操作失败，请核对状态后再试")
        except httpx.HTTPError as exc:
            # A timeout can occur after commit. Never replay a write locally.
            raise HTTPException(503, "写操作结果未知，请核对状态后再试") from exc
    return await asyncio.to_thread(fallback_fn)


# ==================== Data Microservice Routes (:8001) ====================
@app.get("/api/v1/data/overview")
async def gw_data_overview():
    return await _rpc_get(DATA_SERVICE_URL, "/overview", None, data_svc.dataset_overview, cache_key="data:overview", ttl=60.0)


@app.get("/api/v1/data/assets")
async def gw_assets(request: Request, asset_class: Optional[str] = None):
    result = await _rpc_get(
        DATA_SERVICE_URL,
        "/assets",
        {"asset_class": asset_class},
        lambda: data_svc.list_assets(asset_class),
        cache_key=f"data:assets:{asset_class}",
        ttl=60.0,
    )
    return _public_json(request, result) if asset_class is None else result


@app.get("/api/v1/data/assets/{asset_code}/series")
async def gw_asset_series(
    asset_code: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = Query(1500, ge=1, le=15000),
    model: q.Mode = q.DEFAULT,
):
    return await _rpc_get(
        DATA_SERVICE_URL,
        f"/assets/{asset_code}/series",
        {"start_date": start_date, "end_date": end_date, "limit": limit},
        lambda: data_svc.get_asset_series(asset_code, start_date, end_date, limit),
        cache_key=f"data:series:{asset_code}:{start_date}:{end_date}:{limit}",
        ttl=60.0,
    )


@app.get("/api/v1/data/derived/sheets")
async def gw_derived_sheets():
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/derived/sheets",
        None,
        data_svc.list_derived_sheets,
        cache_key="data:derived:sheets",
        ttl=120.0,
    )


@app.get("/api/v1/data/derived/series")
async def gw_derived_series(sheet_name: str, series_name: Optional[str] = None, limit: int = 1000):
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/derived/series",
        {"sheet_name": sheet_name, "series_name": series_name, "limit": limit},
        lambda: data_svc.get_derived_series(sheet_name, series_name, limit),
        cache_key=f"data:derived:{sheet_name}:{series_name}:{limit}",
        ttl=60.0,
    )


@app.get("/api/v1/data/calendar")
async def gw_calendar(
    keyword: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 100,
    major_only: bool = False,
    released_only: bool = False,
    surprise_only: bool = False,
):
    ck = f"data:cal:{keyword}:{start_date}:{end_date}:{limit}:{int(major_only)}:{int(released_only)}:{int(surprise_only)}"
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/calendar",
        {
            "keyword": keyword,
            "start_date": start_date,
            "end_date": end_date,
            "limit": limit,
            "major_only": major_only,
            "released_only": released_only,
            "surprise_only": surprise_only,
        },
        lambda: data_svc.query_macro_calendar(keyword, start_date, end_date, limit, major_only, released_only, surprise_only),
        cache_key=ck,
        ttl=60.0,
    )


@app.get("/api/v1/data/sentiment/daily")
async def gw_sentiment_daily(source_type: Optional[str] = None, limit: int = 400):
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/sentiment/daily",
        {"source_type": source_type, "limit": limit},
        lambda: data_svc.get_sentiment_daily(source_type, limit),
        cache_key=f"data:sent:{source_type}:{limit}",
        ttl=60.0,
    )


@app.get("/api/v1/data/sentiment/feed")
async def gw_sentiment_feed(source_type: str = "news", keyword: Optional[str] = None, limit: int = 50):
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/sentiment/feed",
        {"source_type": source_type, "keyword": keyword, "limit": limit},
        lambda: data_svc.get_sentiment_feed(source_type, keyword, limit),
        cache_key=f"data:sentfeed:{source_type}:{keyword}:{limit}",
        ttl=60.0,
    )


@app.get("/api/v1/data/sentiment/live")
async def gw_sentiment_live(keyword: Optional[str] = None, limit: int = Query(default=50, ge=1, le=100)):
    return await asyncio.to_thread(fetch_live_cls_corpus, keyword, limit)


@app.get("/api/v1/data/sentiment/search")
async def gw_sentiment_search(
    source_type: str = "news",
    keyword: Optional[str] = None,
    page: int = Query(default=1, ge=1, le=50000),
    page_size: int = Query(default=25, ge=1, le=200),
    high_signal_only: bool = Query(default=False),
):
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/sentiment/search",
        {"source_type": source_type, "keyword": keyword, "page": page, "page_size": page_size, "high_signal_only": high_signal_only},
        lambda: data_svc.search_sentiment_corpus(source_type, keyword, page, page_size, high_signal_only),
        cache_key=f"sent:search:{source_type}:{keyword}:{page}:{page_size}:{int(high_signal_only)}",
        ttl=60.0,
    )


@app.get("/api/v1/data/sentiment/narrative-summary")
async def gw_sentiment_narrative_summary(
    keyword: Optional[str] = None,
    source_type: str = Query(default="all", pattern="^(all|news|wechat|reports|tech_x)$"),
    limit: int = Query(default=120, ge=10, le=500),
):
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/sentiment/narrative-summary",
        {"keyword": keyword, "source_type": source_type, "limit": limit},
        lambda: data_svc.get_sentiment_narrative_summary(keyword, source_type, limit),
        cache_key=f"sent:narrative:{source_type}:{keyword}:{limit}",
        ttl=60.0,
    )


@app.post("/api/v1/data/sentiment/analyze")
async def gw_sentiment_analyze(req: data_svc.SentimentAnalyzeRequest):
    return await _rpc_mutate(
        "POST",
        DATA_SERVICE_URL,
        "/sentiment/analyze",
        req.model_dump(),
        lambda: data_svc.analyze_custom_texts(req),
    )


@app.get("/api/v1/data/reports")
async def gw_reports(keyword: Optional[str] = None, institution: Optional[str] = None, limit: int = 50):
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/reports",
        {"keyword": keyword, "institution": institution, "limit": limit},
        lambda: data_svc.list_reports(keyword, institution, limit),
        cache_key=f"data:rep:{keyword}:{institution}:{limit}",
        ttl=120.0,
    )


@app.get("/api/v1/data/reports/{report_id}")
async def gw_report_detail(report_id: int):
    return await _rpc_get(
        DATA_SERVICE_URL,
        f"/reports/{report_id}",
        None,
        lambda: data_svc.get_report_detail(report_id),
        cache_key=f"data:repdetail:{report_id}",
        ttl=120.0,
    )


@app.get("/api/v1/data/quality")
async def gw_quality():
    return await _rpc_get(DATA_SERVICE_URL, "/quality", None, data_svc.get_data_quality, cache_key="data:quality", ttl=120.0)


@app.get("/api/v1/data/quality/quarantine")
async def gw_quality_quarantine(
    request: Request,
    source_file: Optional[str] = None,
    limit: int = 100,
    role: str = Depends(resolve_data_role),
):
    return await _rpc_get(
        DATA_SERVICE_URL,
        "/quality/quarantine",
        {"source_file": source_file, "limit": limit},
        lambda: data_svc.get_quarantine_samples(source_file, limit, role=role),
        request=request,
        cache_key=f"data:quarantine:{role}:{source_file}:{limit}",
        ttl=60.0,
    )


@app.get("/api/v1/data/lineage")
async def gw_lineage():
    return await _rpc_get(DATA_SERVICE_URL, "/lineage", None, data_svc.get_data_lineage, cache_key="data:lineage", ttl=120.0)


@app.post("/api/v1/data/clean/preview")
async def gw_clean_preview(req: data_svc.CleanPreviewRequest):
    return await _rpc_mutate("POST", DATA_SERVICE_URL, "/clean/preview", req.model_dump(), lambda: data_svc.preview_clean(req))


@app.get("/api/v1/data/external")
async def gw_external_alt_data():
    cached = cache.get("data:external")
    if cached is not None:
        return cached
    val = await fetch_external_alt_data()
    cache.set("data:external", val, ttl=300.0)
    return val


@app.get("/api/v1/regimes/export.csv")
async def gw_export_regimes_csv(limit: int = Query(15000, ge=1, le=15000), model: q.Mode = q.DEFAULT):
    rows = await asyncio.to_thread(feature_svc.get_regime_history, None, None, limit, model)
    lines = ["trade_date,regime_id,regime_label,prob_r0,prob_r1,prob_r2,prob_r3,confidence,dataset_split,model"]
    for r in rows:
        lines.append(
            f"{r['trade_date']},{r['regime_id']},{r['regime_label']},{r['prob_r0']},{r['prob_r1']},{r['prob_r2']},{r['prob_r3']},{r['confidence']},{r['dataset_split']},{model}"
        )
    return PlainTextResponse(
        content="\n".join(lines),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=market_regimes_{model}.csv"},
    )


@app.get("/api/v1/reports/daily-brief")
async def gw_daily_research_brief(model: q.Mode = q.DEFAULT) -> Dict[str, Any]:
    """Auto-generate an institutional Market Regime Daily Research Brief in Markdown."""
    reg = _cached(f"regime:v2:{model}:current", lambda: feature_svc.get_current_regime(model), ttl=30.0)
    diag = _cached("feat:v2:diagnostics", feature_svc.get_diagnostics, ttl=120.0)
    dq = _cached("data:quality", data_svc.get_data_quality, ttl=120.0)
    alerts = _cached(f"alert:events:{model}:5", lambda: alert_svc.list_events(limit=5, model=model), ttl=30.0)
    advice = _cached(f"regime:v2:{model}:advice", lambda: feature_svc.get_allocation_advice(model), ttl=60.0)
    syn = advice.get("synergy", {})
    syn_items = (advice.get("allocation_reference") or {}).get("items") or []
    syn_str = " · ".join(
        f"{it['asset']} **`{it['target_pct']}%`** ({it['stance']} `{it['active_delta_pct']:+.1f}%`)"
        for it in syn_items
    )

    if model == "2x2":
        stats = diag["quadrant"]
        alert = stats["alert_validation"]["滞胀"]
        ql = stats.get("latest", reg)
        factors = (stats.get("latest_factor_breakdown") or [])[:6]
        mf_q = stats.get("markov_forecast", {})
        bt_q = stats["backtest"]
        rid = int(reg.get("regime_id", 0))
        w_vec = q.WEIGHTS[rid if 0 <= rid < len(q.WEIGHTS) else 0]
        alloc_row = dict(zip(q.ASSETS, w_vec))
        alloc_str = " · ".join(f"{k} `{int(round(v * 100))}%`" for k, v in alloc_row.items())

        ladder = {r["code"]: r["oos_auc"] for r in (diag.get("multimodal_ablation") or {}).get("ablation_full_oos", [])}
        auc_note = (
            f"五类数据分模态融合样本外风险预警 AUC **`{ladder['M1_M5_FULL']:.4f}`**"
            f"（拼宽表单模型 LR `{ladder['EARLY_LR']:.4f}` / GBDT `{ladder['EARLY_GBDT']:.4f}`）。"
            if {"M1_M5_FULL", "EARLY_LR", "EARLY_GBDT"} <= set(ladder)
            else "五类数据融合 AUC 尚未生成。"
        )

        md_q = [
            f"# 市场状态投研简报 · 增长 × 通胀（{reg['trade_date']}）",
            "",
            "## 1. 宏观四象限核心判定与单因子拆解",
            f"- **当期象限状态**：`{reg['regime_label']}`；增长轴 `{reg['growth']:+.3f}`，通胀轴 `{reg['inflation']:+.3f}`（状态证据权重 **{reg['confidence']:.1%}**，未校准，轴级 ±0.5 滞回防抖）。",
        ]
        if factors:
            f_str = "；".join(f"[{f['axis']}] {f['name']} (`{f['zscore']:+.2f}σ`)" for f in factors)
            md_q.append(f"- **核心驱动原语 Top {len(factors)}**：{f_str}。")
        compass = advice.get("macro_compass", {})
        ex2 = compass.get("extended_2x2") or {}
        if ex2:
            md_q.append(
                f"- **本平台 2×2 模型延伸跟踪（截至 {ex2['as_of']}）**：`{ex2['regime_label']}`（增长 `{ex2['growth']:+.2f}` / 通胀 `{ex2['inflation']:+.2f}`；"
                f"仅 {ex2['inputs_used']}/{ex2['inputs_total']} 项输入有更新，仅供参考）。"
            )
        us = compass.get("external_macro") or {}
        if us.get("us_quadrant_label"):
            md_q.append(f"- **美国月度模型（工业产出 × CPI，截至 {us.get('as_of')}）**：`{us['us_quadrant_label']}`；与本平台 2×2 是两套独立模型。")
        md_q.extend(["", "## 2. 马尔可夫多周期象限转移预测"])
        if mf_q:
            for lbl, p0, p5, p20 in zip(mf_q["labels"], mf_q["t0"], mf_q["t5"], mf_q["t20"]):
                md_q.append(f"- **{lbl}**：T+0 `{p0}%` → T+5日 `{p5}%` → T+20日 `{p20}%`")
        md_q.extend(
            [
                "",
                "## 3. 大类资产配置建议与回测绩效",
                f"- **双模型×五模态协同结论**：**{syn.get('headline', '')}**（五模态融合尾部回撤概率 `{syn.get('multimodal_stress_prob_pct', 50.0)}%`）—— {syn.get('action_advice', '')}",
                f"- **当期协同配置参考单（相对 60/40 基准偏离）**：{syn_str}。",
                f"- **象限纯战略基准权重**：{alloc_str}（单边换手成本 `10 bps`，严格以 `t-1` 收盘信号定权）。",
                f"- **回测超额夏普表现**：全期配置超额夏普 **`{bt_q['strategy']['excess_sharpe']}`**，样本外（2022–2026）超额夏普 **`{bt_q['oos_strategy']['excess_sharpe']}`**（同期 60/40 基准 `{bt_q['oos_benchmark']['excess_sharpe']}`）；{auc_note}",
                f"- **滞胀风险提前预警验证**：20 日内权益回撤 ≥3% 基准率 `{alert['base_rate']:.1%}`，滞胀状态命中增益 Lift **`{alert['lift']}×`**。",
                "",
                "## 4. 五类数据治理健康度与近期预警",
                f"- **数仓质量门禁**：{dq['summary'].get('denominator_note', '')}，完整率 `{dq['summary']['overall_completeness_pct']}%`，时效率 `{dq['summary'].get('overall_timeliness_pct', 100.0)}%`。",
                f"- **近期触发预警（Top 3）**：" + ("；".join(a["title"] for a in alerts[:3]) if alerts else "当前无未处置高危预警"),
            ]
        )
        return {"trade_date": reg["trade_date"], "model": model, "markdown": "\n".join(md_q)}

    ex = diag.get("explainability", {})
    mf = diag.get("markov_forecast", {})
    bt = diag.get("backtest", {})
    cases = diag.get("transition_cases", [])

    md_lines = [
        f"# 市场状态投研简报 ({reg['trade_date']})",
        "",
        "## 1. 核心状态判断与归因",
        f"- **最近一期历史状态**：`{reg['regime_label']}`（因果平滑后验概率 **{reg['confidence']*100:.1f}%**）",
        f"- **AI 归因摘要**：{ex.get('summary_cn', '')}",
        f"- **口径说明**：{ex.get('confidence_methodology', '')}",
        "",
        "## 2. 马尔可夫多周期转移概率预测",
    ]
    if mf:
        for lbl, p0, p5, p20 in zip(mf["labels"], mf["t0"], mf["t5"], mf["t20"]):
            md_lines.append(f"- **{lbl}**：T+0 `{p0}%` → T+5日 `{p5}%` → T+20日 `{p20}%`")

    md_lines.extend(
        [
            "",
            "## 3. 大类资产配置参考与回测验证摘要",
            f"- **双模型×五模态协同结论**：**{syn.get('headline', '')}** —— {syn.get('action_advice', '')}",
            f"- **当期五大类资产协同参考权重**：{syn_str}。",
            f"- **Regime 动态配置策略 (2005–2026)**：全周期收益风险比 **`{bt['strategy_metrics']['sharpe']}`**，最大回撤 `{bt['strategy_metrics']['max_drawdown_pct']}%`（60/40 基准收益风险比 `{bt['benchmark_metrics']['sharpe']}`，最大回撤 `{bt['benchmark_metrics']['max_drawdown_pct']}%`）。",
        ]
    )
    macro_file = PROJECT_ROOT / "data/reference/market_layers.json"
    if macro_file.is_file():
        macro = json.loads(macro_file.read_text(encoding="utf-8"))
        day = macro["last_five"][-1]
        md_lines.extend(
            [
                "",
                "### 美国增长与通胀（外部更新）",
                f"- {day['date']}：{day['label']}，工业产出公布于 {day['ip_released']}，CPI 公布于 {day['cpi_released']}。VIX {day['vix']}。",
            ]
        )
    for c in cases[:2]:
        md_lines.append(
            f"- **历史切换案例 ({c['switch_date']})**：{c['from_regime']} → {c['to_regime']}（持续 {c['duration_days']} 天），后20日标普500 `{c['fwd_20d_returns_pct']['标普500']}%`、黄金 `{c['fwd_20d_returns_pct']['COMEX黄金']}%`。"
        )
    md_lines.extend(
        [
            "",
            "## 4. 数据治理与近期预警",
            f"- **五类数据质量**：{dq['summary'].get('denominator_note', '')}，完整率 `{dq['summary']['overall_completeness_pct']}%`，时效率 `{dq['summary'].get('overall_timeliness_pct', 100.0)}%`。",
            f"- **近期触发预警（Top 3）**：" + ("；".join(a["title"] for a in alerts[:3]) if alerts else "无"),
        ]
    )
    return {"trade_date": reg["trade_date"], "markdown": "\n".join(md_lines)}


# ==================== Feature & Regime Microservice Routes (:8002) ====================
@app.get("/api/v1/features/registry")
async def gw_feature_registry():
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/features/registry",
        None,
        feature_svc.list_features,
        cache_key="feat:registry",
        ttl=120.0,
    )


@app.get("/api/v1/features/versions")
async def gw_feature_versions():
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/features/versions",
        None,
        feature_svc.list_feature_versions,
        cache_key="feat:versions",
        ttl=120.0,
    )


@app.get("/api/v1/features/series")
async def gw_feature_series(feature_code: str, limit: int = 500):
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/features/series",
        {"feature_code": feature_code, "limit": limit},
        lambda: feature_svc.get_feature_series(feature_code, limit),
        cache_key=f"feat:series:{feature_code}:{limit}",
        ttl=60.0,
    )


@lru_cache(maxsize=4)
def _cockpit_payload(raw: bytes, model: str) -> bytes:
    """The overview only needs one NAV chart. Preserve every point in that chart."""
    doc = json.loads(raw)
    backtest, quad = doc["backtest"], doc["quadrant"]
    panel = {key: backtest[key] for key in (
        "strategy_metrics", "benchmark_metrics", "oos_strategy_metrics", "oos_benchmark_metrics"
    )}
    summary = {key: quad[key] for key in ("latest", "end", "latest_factor_breakdown", "backtest")}
    source = quad["curves"] if model == "2x2" else backtest
    series = {key: source[key] for key in ("dates", "strategy_nav", "benchmark_nav")}
    if model == "2x2":
        summary["curves"] = series
    else:
        panel.update(series)
    return json.dumps({
        "backtest": panel, "quadrant": summary, "explainability": doc["explainability"],
        "transition_cases": doc["transition_cases"],
    }, ensure_ascii=False, separators=(",", ":")).encode()


@lru_cache(maxsize=8)
def _representations(raw: bytes):
    # A weak entity tag is shared by gzip and identity representations.
    return 'W/"' + hashlib.sha256(raw).hexdigest() + '"', gzip.compress(raw, compresslevel=6, mtime=0)


def _public_json(request: Request, response: Response, body: bytes | None = None):
    if response.status_code != 200:
        return response
    raw = response.body if body is None else body
    tag, packed = _representations(raw)
    headers = {"ETag": tag, "Cache-Control": "private, no-cache", "Vary": "Accept-Encoding"}
    candidates = request.headers.get("if-none-match", "").split(",")
    if any(item.strip().removeprefix("W/") in ("*", tag[2:]) for item in candidates):
        return Response(status_code=304, headers=headers)
    if any(coding.strip() == "gzip" for coding in request.headers.get("accept-encoding", "").lower().split(",")):
        raw = packed
        headers["Content-Encoding"] = "gzip"
    return Response(raw, media_type="application/json", headers=headers)


@app.get("/api/v1/features/diagnostics")
async def gw_diagnostics(request: Request, view: Literal["full", "cockpit"] = "full", model: q.Mode = q.DEFAULT):
    """Full diagnostics by default. The cockpit projection returns the active model's full NAV series."""
    result = await _rpc_get(
        FEATURE_SERVICE_URL, "/features/diagnostics", None, feature_svc.get_diagnostics,
        cache_key="feat:v2:diagnostics", ttl=120.0,
    )
    body = None
    if result.status_code == 200 and view == "cockpit":
        body = _cockpit_payload(result.body, model)
    return _public_json(request, result, body)


@app.get("/api/v1/features/multimodal-ablation")
async def gw_multimodal_ablation():
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/features/multimodal-ablation",
        None,
        feature_svc.get_multimodal_ablation,
        cache_key="feat:v2:multimodal_ablation",
        ttl=180.0,
    )


@app.get("/api/v1/regimes/macro")
def gw_macro_layers():
    path = PROJECT_ROOT / "data/reference/market_layers.json"
    if not path.is_file():
        raise HTTPException(503, "请先运行 python -m pipeline.market_layers")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/data/asset-extensions")
def gw_asset_extensions():
    path = PROJECT_ROOT / "data/reference/asset_extensions.json"
    if not path.is_file():
        return {}
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/regimes/current")
async def gw_regime_current(model: q.Mode = q.DEFAULT):
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/regimes/current",
        {"model": model},
        lambda: feature_svc.get_current_regime(model),
        cache_key=f"regime:v2:{model}:current",
        ttl=30.0,
    )


@app.get("/api/v1/regimes/history")
async def gw_regime_history(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = Query(1500, ge=1, le=15000),
    model: q.Mode = q.DEFAULT,
):
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/regimes/history",
        {"start_date": start_date, "end_date": end_date, "limit": limit, "model": model},
        lambda: feature_svc.get_regime_history(start_date, end_date, limit, model),
        cache_key=f"regime:v2:{model}:history:{start_date}:{end_date}:{limit}",
        ttl=60.0,
    )


@app.post("/api/v1/regimes/simulate")
async def gw_regime_simulate(req: feature_svc.WhatIfRequest):
    return await _rpc_mutate("POST", FEATURE_SERVICE_URL, "/regimes/simulate", req.model_dump(), lambda: feature_svc.simulate_regime(req))


@app.get("/api/v1/regimes/snapshot")
async def gw_regime_snapshot(trade_date: Optional[str] = None):
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/regimes/snapshot",
        {"trade_date": trade_date},
        lambda: feature_svc.get_regime_snapshot(trade_date),
        cache_key=f"regime:v2:snapshot:{trade_date or 'latest'}",
        ttl=120.0,
    )


@app.post("/api/v1/regimes/backtest-custom")
async def gw_regime_backtest_custom(req: feature_svc.CustomBacktestRequest):
    return await _rpc_mutate(
        "POST",
        FEATURE_SERVICE_URL,
        "/regimes/backtest-custom",
        req.model_dump(),
        lambda: feature_svc.run_custom_backtest(req),
    )


@app.get("/api/v1/regimes/allocation-advice")
async def gw_allocation_advice(model: q.Mode = q.DEFAULT):
    return await _rpc_get(
        FEATURE_SERVICE_URL,
        "/regimes/allocation-advice",
        {"model": model},
        lambda: feature_svc.get_allocation_advice(model),
        cache_key=f"regime:v2:{model}:advice",
        ttl=60.0,
    )


@app.get("/api/v1/regimes/allocation-advice.csv")
async def gw_allocation_advice_csv(model: q.Mode = q.DEFAULT):
    resp = await gw_allocation_advice(model)
    adv = json.loads(resp.body.decode("utf-8")) if hasattr(resp, "body") else resp
    as_of = adv.get("as_of", "")
    mc = adv.get("macro_compass", {})
    syn = adv.get("synergy", {})
    lines = [
        "\ufefftrade_date,selected_model,quadrant_state,gmm_state,synergy_signal,multimodal_stress_prob_pct,asset,role,target_weight_pct,strategic_2x2_pct,tactical_gmm_pct,benchmark_60_40_pct,active_delta_pct,stance,hist_state_ann_return_pct"
    ]
    for it in (adv.get("allocation_reference") or {}).get("items") or []:
        lines.append(
            f"{as_of},{model},{mc.get('regime_label','')},{syn.get('tactical_gmm',{}).get('label','')},"
            f"{syn.get('headline','')},{syn.get('multimodal_stress_prob_pct',50.0)},"
            f"{it['asset']},{it['role']},{it['target_pct']},{it['strategic_2x2_pct']},{it['tactical_gmm_pct']},"
            f"{it['benchmark_60_40_pct']},{it['active_delta_pct']:+.1f},{it['stance']},{it['hist_regime_ann_return_pct']}"
        )
    return PlainTextResponse(
        content="\n".join(lines),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=allocation_reference_{model}_{as_of}.csv"},
    )


@app.get("/api/v1/system/services")
async def gw_service_registry() -> Dict[str, Any]:
    """Service Governance Registry: honest LOCAL_IN_PROCESS in local mode, real HTTP /health probe in docker mode."""
    if STORAGE_MODE == "docker" and DATA_SERVICE_URL:
        targets = [
            ("data-service", 8001, f"{DATA_SERVICE_URL}/health", "REST/MySQL+ClickHouse+MinIO"),
            ("feature-service", 8002, f"{FEATURE_SERVICE_URL}/health", "REST/MySQL+ClickHouse+ML"),
            ("alert-service", 8003, f"{ALERT_SERVICE_URL}/health", "REST/MySQL+CEP"),
        ]
        svcs = [
            {
                "name": "api-gateway",
                "port": 8000,
                "status": "UP",
                "mode": "DOCKER_HTTP",
                "latency_ms": 0.1,
                "protocol": "REST+GraphQL+WS",
            }
        ]
        client = _rpc_client or httpx.AsyncClient(timeout=2.0)
        for name, port, url, proto in targets:
            t0 = time.perf_counter()
            try:
                r = await client.get(url)
                st = "UP" if r.status_code == 200 else f"HTTP_{r.status_code}"
            except Exception:
                st = "UNREACHABLE"
            svcs.append(
                {
                    "name": name,
                    "port": port,
                    "status": st,
                    "mode": "DOCKER_HTTP",
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "protocol": proto,
                }
            )
        if _rpc_client is None:
            await client.aclose()
        return {"gateway_mode": STORAGE_MODE, "services": svcs, "cache": cache.stats(), "middleware": probe_middleware_status()}

    return {
        "gateway_mode": STORAGE_MODE,
        "services": [
            {"name": "api-gateway", "port": 8000, "status": "UP", "mode": "LOCAL_HTTP", "protocol": "REST+GraphQL+WS"},
            {"name": "data-service", "port": 8001, "status": "IN_PROCESS", "mode": "LOCAL_MODULE", "protocol": "Python Module (Docker: HTTP :8001)"},
            {"name": "feature-service", "port": 8002, "status": "IN_PROCESS", "mode": "LOCAL_MODULE", "protocol": "Python Module (Docker: HTTP :8002)"},
            {"name": "alert-service", "port": 8003, "status": "IN_PROCESS", "mode": "LOCAL_MODULE", "protocol": "Python Module (Docker: HTTP :8003)"},
        ],
        "cache": cache.stats(),
        "middleware": probe_middleware_status(),
    }


# ==================== Alert & CEP Microservice Routes (:8003) ====================
@app.get("/api/v1/alerts/rules")
async def gw_alert_rules(model: q.Mode = q.DEFAULT):
    return await _rpc_get(
        ALERT_SERVICE_URL,
        "/rules",
        {"model": model},
        lambda: alert_svc.list_rules(model),
        cache_key=f"alert:rules:{model}",
        ttl=60.0,
    )


@app.post("/api/v1/alerts/rules")
async def gw_create_alert_rule(request: Request, req: alert_svc.RuleCreateRequest, user: Dict[str, Any] = Depends(require_admin)):
    res = await _rpc_mutate("POST", ALERT_SERVICE_URL, "/rules", req.model_dump(), lambda: alert_svc.create_rule(req), request=request)
    cache.invalidate_prefix("alert:")
    json_cache.invalidate_prefix("alert:")
    return res


@app.delete("/api/v1/alerts/rules/{rule_code}")
async def gw_delete_alert_rule(request: Request, rule_code: str, user: Dict[str, Any] = Depends(require_admin)):
    res = await _rpc_mutate("DELETE", ALERT_SERVICE_URL, f"/rules/{rule_code}", None, lambda: alert_svc.soft_delete_rule(rule_code), request=request)
    cache.invalidate_prefix("alert:")
    json_cache.invalidate_prefix("alert:")
    return res


@app.get("/api/v1/alerts/events")
async def gw_alert_events(limit: int = 50, model: q.Mode = q.DEFAULT):
    return await _rpc_get(
        ALERT_SERVICE_URL,
        "/events",
        {"limit": limit, "model": model},
        lambda: alert_svc.list_events(limit, model),
        cache_key=f"alert:events:{model}:{limit}",
        ttl=30.0,
    )


@app.post("/api/v1/alerts/events/ack")
async def gw_ack_alerts(request: Request, req: alert_svc.EventAckRequest, user: Dict[str, Any] = Depends(require_auth)):
    res = await _rpc_mutate("POST", ALERT_SERVICE_URL, "/events/ack", req.model_dump(), lambda: alert_svc.ack_events(req), request=request)
    cache.invalidate_prefix("alert:")
    json_cache.invalidate_prefix("alert:")
    return res


@app.post("/api/v1/alerts/events/{event_id}/ack")
async def gw_ack_alert(request: Request, event_id: int, user: Dict[str, Any] = Depends(require_auth)):
    res = await _rpc_mutate("POST", ALERT_SERVICE_URL, f"/events/{event_id}/ack", None, lambda: alert_svc.ack_event(event_id), request=request)
    cache.invalidate_prefix("alert:")
    json_cache.invalidate_prefix("alert:")
    return res


@app.post("/api/v1/alerts/evaluate")
async def gw_evaluate_alerts(request: Request, user: Dict[str, Any] = Depends(require_admin)):
    res = await _rpc_mutate("POST", ALERT_SERVICE_URL, "/evaluate", None, alert_svc.trigger_evaluation, request=request)
    cache.invalidate_prefix("alert:")
    json_cache.invalidate_prefix("alert:")
    return res


@app.get("/api/v1/alerts/recipients")
async def gw_list_recipients(request: Request, user: Dict[str, Any] = Depends(require_admin)):
    return await _rpc_get(ALERT_SERVICE_URL, "/recipients", None, alert_svc.list_recipients, request=request)


@app.post("/api/v1/alerts/recipients")
async def gw_create_recipient(request: Request, req: alert_svc.RecipientCreateRequest, user: Dict[str, Any] = Depends(require_admin)):
    return await _rpc_mutate("POST", ALERT_SERVICE_URL, "/recipients", req.model_dump(), lambda: alert_svc.create_recipient(req), request=request)


@app.delete("/api/v1/alerts/recipients/{recipient_id}")
async def gw_delete_recipient(request: Request, recipient_id: int, user: Dict[str, Any] = Depends(require_admin)):
    return await _rpc_mutate("DELETE", ALERT_SERVICE_URL, f"/recipients/{recipient_id}", None, lambda: alert_svc.delete_recipient(recipient_id), request=request)


@app.get("/api/v1/alerts/dispatches")
async def gw_list_dispatches(request: Request, limit: int = 30, user: Dict[str, Any] = Depends(require_admin)):
    return await _rpc_get(ALERT_SERVICE_URL, "/dispatches", {"limit": limit}, lambda: alert_svc.list_dispatches(limit=limit), request=request)


@app.post("/api/v1/alerts/notify/test")
async def gw_test_notify(request: Request, req: alert_svc.TestNotifyRequest, user: Dict[str, Any] = Depends(require_admin)):
    return await _rpc_mutate("POST", ALERT_SERVICE_URL, "/notify/test", req.model_dump(), lambda: alert_svc.send_test_notify(req), request=request)


@app.post("/api/v1/alerts/stream/simulate", dependencies=STREAM_WRITE)
async def gw_stream_simulate(req: alert_svc.StreamTickRequest):
    """Submit a price event for rolling features, online risk estimates and WebSocket delivery."""
    try:
        ev = await stream_engine.ingest_and_push(
            req.asset_code,
            req.trade_date,
            req.value,
            source="api_tick",
            bar_freq=req.bar_freq,
        )
        if ev.get("cep_alert"):
            cache.invalidate_prefix("alert:")
            json_cache.invalidate_prefix("alert:")
        return ev
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (TimeoutError, RuntimeError) as exc:
        raise HTTPException(503, str(exc) or "Kafka/Flink 响应超时") from exc


class StreamControlRequest(BaseModel):
    mode: str = "replay_2020"  # replay_2020 | replay_2022 | binance_btc
    interval_ms: int = 180


@app.post("/api/v1/stream/start")
async def gw_stream_start(req: StreamControlRequest, user: Dict[str, Any] = Depends(require_admin)):
    if stream_engine.kafka is not None and not stream_engine.kafka.ready.is_set():
        raise HTTPException(503, "Kafka/Flink 尚未就绪")
    return await stream_engine.start_feed(mode=req.mode, interval_ms=req.interval_ms)


@app.post("/api/v1/stream/stop")
async def gw_stream_stop(user: Dict[str, Any] = Depends(require_admin)):
    return await stream_engine.stop_feed()


@app.get("/api/v1/features/latest")
async def latest_feature(request: Request, asset_code: str = Query(min_length=1, max_length=64),
                         bar_freq: str = Query(default="1d", pattern="^(1d|tick)$")):
    """Last received Flink event for this asset and frequency, including source and trading day."""
    from redis.exceptions import RedisError

    hot = getattr(request.app.state, "hot", None)
    if hot is None:
        raise HTTPException(503, "需要 Docker 实时流和 Redis")
    try:
        raw = await hot.get(f"feature:latest:{bar_freq}:{asset_code}")
    except RedisError as exc:
        raise HTTPException(503, "Redis 暂不可用") from exc
    if not raw:
        raise HTTPException(404, "尚无该资产和频率的实时特征")
    return Response(content=raw, media_type="application/json")


@app.get("/api/v1/stream/status")
async def gw_stream_status():
    return stream_engine.status()


@app.post("/api/v1/stream/benchmark", dependencies=STREAM_WRITE)
async def gw_stream_benchmark(n_events: int = Query(default=100_000, ge=10_000, le=500_000)):
    """Measure the single-process NumPy kernel only. For Kafka and Flink use FlinkClusterBench."""
    return await asyncio.to_thread(stream_engine.run_throughput_benchmark, n_events)


# ==================== Live A-Share Market Feed (Eastmoney + Tencent Failover) ====================
@app.get("/api/v1/market/ashare/live")
async def gw_ashare_live(refresh: bool = False):
    """Fetch live A-share core index & stock quotes (Eastmoney primary, Tencent fallback)."""
    return await asyncio.to_thread(fetch_ashare_quotes, refresh)


@app.get("/api/v1/market/ashare/intraday")
async def gw_ashare_intraday(secid: str = Query(default="1.000001")):
    """Fetch today's real 1-minute A-share intraday curve for live display or after-hours tape replay."""
    return await asyncio.to_thread(fetch_ashare_intraday, secid)


# ==================== Event-Driven Millisecond WebSocket Push ====================
@app.websocket("/ws/realtime")
async def websocket_realtime(ws: WebSocket):
    await ws.accept()
    stream_engine.clients.add(ws)
    _metrics["ws_connections"] = len(stream_engine.clients)
    try:
        regime = _cached(f"regime:v2:{q.DEFAULT}:current", feature_svc.get_current_regime, ttl=30.0)
        await ws.send_json(
            {
                "type": "regime_heartbeat",
                "timestamp": time.strftime("%H:%M:%S"),
                "current_regime": {
                    "trade_date": regime["trade_date"],
                    "regime_id": regime["regime_id"],
                    "regime_label": regime["regime_label"],
                    "confidence": regime["confidence"],
                },
                "feed_mode": stream_engine.feed_mode,
                "events_processed": stream_engine.events_processed,
            }
        )
        while True:
            try:
                await asyncio.wait_for(ws.receive_text(), timeout=15.0)
            except asyncio.TimeoutError:
                await ws.send_json({"type": "ping", "timestamp": time.strftime("%H:%M:%S"), "feed_mode": stream_engine.feed_mode})
    except WebSocketDisconnect:
        pass
    finally:
        stream_engine.clients.discard(ws)
        _metrics["ws_connections"] = len(stream_engine.clients)


# ==================== Serve Self-Developed Web Dashboard ====================
FRONTEND_PUBLIC = PROJECT_ROOT / "frontend" / "public"
if FRONTEND_PUBLIC.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_PUBLIC)), name="static")


@app.get("/", response_class=HTMLResponse)
def serve_spa():
    index_path = FRONTEND_PUBLIC / "standalone.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return HTMLResponse("<h1>Market Regime Intelligence Platform API Gateway</h1><p>Visit <a href='/docs'>/docs</a> or <a href='/graphql'>/graphql</a>.</p>")


# Read-replica worker pool routes: serves all stateless read-only Data/Feature/Regime/Brief GET queries + GraphQL,
# while strictly keeping /api/v1/alerts/*, /api/v1/stream/*, mutations, and /ws/* on the primary api-gateway.
_READ_PATH_RE = re.compile(
    r"^("
    r"/health"
    r"|/api/v1/regimes/(current|history|macro|snapshot|allocation-advice|allocation-advice\.csv|export\.csv)"
    r"|/api/v1/data/(overview|assets|assets/[^/]+/series|derived/(sheets|series)|calendar|sentiment/(daily|feed|search|narrative-summary)|reports|reports/\d+|quality|quality/quarantine|lineage|asset-extensions)"
    r"|/api/v1/features/(registry|versions|series|diagnostics|multimodal-ablation)"
    r"|/api/v1/reports/daily-brief"
    r")$"
)


async def read_app(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] == "lifespan":
        await app(scope, receive, send)
        return

    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return

    method, path = scope["method"], scope["path"]
    if (method in {"GET", "HEAD", "OPTIONS"} and _READ_PATH_RE.match(path)) or (
        path == "/graphql" and method in {"GET", "POST", "OPTIONS"}
    ):
        await app(scope, receive, send)
        return

    await PlainTextResponse("Not Found", status_code=404)(scope, receive, send)
