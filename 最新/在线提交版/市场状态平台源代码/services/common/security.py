"""JWT Auth, RBAC, Data-Level Permissions, Caffeine-style TTL L1 + Redis L2 Cache, and Proxy-Aware Rate Limiter."""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, Optional

import jwt
from pipeline.portfolio import VERSION as CALCULATION_VERSION
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

JWT_SECRET = os.getenv("JWT_SECRET") or secrets.token_hex(32)
JWT_ALGO = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "720"))

bearer_scheme = HTTPBearer(auto_error=False)

DATA_PERMISSION_MATRIX: Dict[str, Dict[str, Any]] = {
    "viewer": {
        "level": 1,
        "label": "公开访客 (Viewer)",
        "allowed_datasets": ["price", "derived_summary", "calendar", "sentiment", "reports_public"],
        "unmasked_quarantine_raw": False,
        "unmasked_anonymized_meta": False,
        "can_ack_alerts": False,
        "can_manage_rules_and_stream": False,
    },
    "analyst": {
        "level": 2,
        "label": "投研分析师 (Analyst)",
        "allowed_datasets": ["price", "derived_full", "calendar", "sentiment", "reports_full", "quarantine_raw"],
        "unmasked_quarantine_raw": True,
        "unmasked_anonymized_meta": True,
        "can_ack_alerts": True,
        "can_manage_rules_and_stream": False,
    },
    "admin": {
        "level": 3,
        "label": "系统管理员 (Admin)",
        "allowed_datasets": ["ALL"],
        "unmasked_quarantine_raw": True,
        "unmasked_anonymized_meta": True,
        "can_ack_alerts": True,
        "can_manage_rules_and_stream": True,
    },
}


def create_access_token(username: str, role: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=JWT_EXPIRE_MINUTES)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)


def decode_access_token(token: str) -> Dict[str, Any]:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token 已过期") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的认证 Token") from exc


def require_auth(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme)) -> Dict[str, Any]:
    if creds is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录后再执行该操作")
    return decode_access_token(creds.credentials)


def require_admin(user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="权限不足：该写操作仅限 admin 角色执行")
    return user


def optional_auth(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme)) -> Optional[Dict[str, Any]]:
    if creds is None:
        return None
    return decode_access_token(creds.credentials)


def resolve_data_role(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme)) -> str:
    """Resolve effective RBAC data-access tier (`viewer` | `analyst` | `admin`)."""
    if creds is None:
        return "viewer"
    try:
        payload = jwt.decode(creds.credentials, JWT_SECRET, algorithms=[JWT_ALGO])
        role = str(payload.get("role", "viewer")).lower()
        return role if role in DATA_PERMISSION_MATRIX else "viewer"
    except Exception:
        return "viewer"


def extract_client_ip(request: Request) -> str:
    """Extract client IP honoring reverse-proxy headers (`X-Real-IP` / `X-Forwarded-For`)."""
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    xri = request.headers.get("x-real-ip", "").strip()
    if xri:
        return xri
    return request.client.host if request.client else "unknown"


class LocalTTLCache:
    """Thread-safe Caffeine-style bounded LRU + TTL L1 cache with optional Redis L2 distributed cache."""

    def __init__(self, maxsize: int = 512, default_ttl: float = 30.0, *, use_redis: bool = True):
        self.maxsize = maxsize
        self.default_ttl = default_ttl
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.l2_hits = 0
        self.misses = 0
        self._redis = self._init_redis() if use_redis else None

    @property
    def has_redis(self) -> bool:
        return self._redis is not None

    @staticmethod
    def _init_redis():
        host = os.getenv("REDIS_HOST", "").strip()
        if not host:
            return None
        try:
            import redis

            client = redis.Redis(
                host=host,
                port=int(os.getenv("REDIS_PORT", "6379")),
                password=os.getenv("REDIS_PASSWORD") or None,
                db=int(os.getenv("REDIS_DB", "0")),
                socket_connect_timeout=0.4,
                socket_timeout=0.4,
                decode_responses=True,
            )
            client.ping()
            return client
        except Exception:
            return None

    def get(self, key: str) -> Optional[Any]:
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is not None:
                exp, val = item
                if exp >= now:
                    self._store.move_to_end(key)
                    self.hits += 1
                    return val
                del self._store[key]

        # L2 Redis lookup if connected
        if self._redis is not None:
            try:
                raw = self._redis.get(f"fintech:object:{CALCULATION_VERSION}:{key}")
                if raw is not None:
                    val = json.loads(raw)
                    with self._lock:
                        self._store[key] = (now + self.default_ttl, val)
                        self._store.move_to_end(key)
                        while len(self._store) > self.maxsize:
                            self._store.popitem(last=False)
                        self.l2_hits += 1
                    return val
            except Exception:
                pass

        with self._lock:
            self.misses += 1
        return None

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        ttl_s = ttl if ttl is not None else self.default_ttl
        exp = time.monotonic() + ttl_s
        with self._lock:
            self._store[key] = (exp, value)
            self._store.move_to_end(key)
            while len(self._store) > self.maxsize:
                self._store.popitem(last=False)
        if self._redis is not None:
            try:
                self._redis.set(f"fintech:object:{CALCULATION_VERSION}:{key}", json.dumps(value, ensure_ascii=False, default=str), ex=max(int(ttl_s), 5))
            except Exception:
                pass

    def invalidate_prefix(self, prefix: str) -> None:
        with self._lock:
            keys = [k for k in self._store if k.startswith(prefix)]
            for k in keys:
                del self._store[k]
        if self._redis is not None:
            try:
                for rk in self._redis.scan_iter(match=f"fintech:object:{CALCULATION_VERSION}:{prefix}*"):
                    self._redis.delete(rk)
            except Exception:
                pass

    def stats(self) -> Dict[str, Any]:
        total = self.hits + self.l2_hits + self.misses
        return {
            "backend": "L1_LOCAL+REDIS_L2" if self._redis is not None else "L1_LOCAL",
            "entries": len(self._store),
            "hits": self.hits,
            "l2_hits": self.l2_hits,
            "misses": self.misses,
            "hit_rate_pct": round(100.0 * (self.hits + self.l2_hits) / max(total, 1), 2),
        }


class SlidingWindowRateLimiter:
    """Thread-safe per-IP sliding window rate limiter."""

    def __init__(self, max_requests: int = 300, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._buckets.setdefault(client_key, deque())
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)
            return True


def rate_limit_dependency(limiter: SlidingWindowRateLimiter):
    async def _check(request: Request):
        ip = extract_client_ip(request)
        if not limiter.allow(ip):
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="请求过于频繁，请稍后重试")

    return _check
