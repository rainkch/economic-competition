"""Short, bounded reuse of validated, anonymous dashboard reads.

Lives inside admission control, timing and CORS. Neither authenticated data, mutable
alerts, streamed responses nor conditional requests participate.
"""
from __future__ import annotations

import asyncio
import json
from functools import lru_cache

from graphql import GraphQLError, parse
from graphql.language.ast import FieldNode, OperationDefinitionNode
from starlette.types import ASGIApp, Receive, Scope, Send

from services.common.security import LocalTTLCache

PUBLIC_GET = frozenset("/api/v1/" + route for route in (
    "data/assets", "data/overview", "data/lineage", "data/quality",
    "features/registry", "features/versions", "features/diagnostics", "features/multimodal-ablation",
    "regimes/current", "regimes/allocation-advice", "regimes/macro",
))
_SKIP = {b"authorization", b"cookie", b"range", b"if-match", b"if-none-match", b"if-modified-since",
         b"if-unmodified-since", b"cache-control", b"pragma", b"content-encoding", b"transfer-encoding"}
responses = LocalTTLCache(maxsize=96, default_ttl=2.0, use_redis=False)


@lru_cache(maxsize=128)
def public_graphql(payload: bytes) -> bool:
    """Only a single query made entirely of the two public, read-only root fields."""
    try:
        data = json.loads(payload)
        if not isinstance(data, dict) or not isinstance(data.get("query"), str):
            return False
        if set(data) - {"query", "variables", "operationName"}:
            return False
        doc = parse(data["query"], max_tokens=300)
        if len(doc.definitions) != 1:
            return False
        op = doc.definitions[0]
        return (isinstance(op, OperationDefinitionNode) and op.operation.value == "query" and
                all(isinstance(f, FieldNode) and f.name.value in ("currentRegime", "assets")
                    for f in op.selection_set.selections))
    except (GraphQLError, ValueError, RecursionError, UnicodeError):
        return False


class SnapshotResponses:
    def __init__(self, app: ASGIApp):
        self.app = app
        self._inflight = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        graphql = path == "/graphql" and method == "POST"
        if not graphql and not (method == "GET" and path in PUBLIC_GET):
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        query = scope.get("query_string", b"")
        if _SKIP.intersection(headers) or len(query) > 256:
            return await self.app(scope, receive, send)
        payload = b""
        if graphql:
            size = headers.get(b"content-length", b"")
            if (not size.isdigit() or len(size) > 4 or int(size) > 4096 or
                    headers.get(b"content-type", b"").split(b";")[0].lower() != b"application/json"):
                return await self.app(scope, receive, send)
            first = await receive()
            original_receive = receive
            pending = [first]

            async def replay():
                return pending.pop() if pending else await original_receive()

            receive = replay
            payload = first.get("body", b"")
            if (first["type"] != "http.request" or first.get("more_body") or
                    len(payload) != int(size) or not public_graphql(payload)):
                return await self.app(scope, receive, send)
        key = (method, path, query, headers.get(b"accept"), headers.get(b"accept-encoding"),
               headers.get(b"content-type"), payload)
        hit = responses.get(key)
        # Collapse a simultaneous miss per process. Waiters only reuse a validated
        # response. They never inherit the first caller's errors or credentials.
        first_reader = False
        event = None
        if hit is None:
            event = self._inflight.get(key)
            if event is not None:
                await event.wait()
                hit = responses.get(key)
            elif len(self._inflight) < 96:
                first_reader = True
                event = self._inflight[key] = asyncio.Event()
        if hit is not None:
            response_headers, body = hit
            await send({"type": "http.response.start", "status": 200, "headers": list(response_headers)})
            await send({"type": "http.response.body", "body": body})
            return

        valid_headers = None

        async def store(message):
            nonlocal valid_headers
            if message["type"] == "http.response.start" and message["status"] == 200:
                hdr = dict(message["headers"])
                policy = hdr.get(b"cache-control", b"").lower()
                if (b"set-cookie" not in hdr and b"x-snapshot-age" not in hdr
                        and not any(v in policy for v in (b"no-store", b"private", b"no-cache"))
                        and hdr.get(b"vary", b"").lower() in (b"", b"accept-encoding") and
                        hdr.get(b"content-type", b"").startswith(b"application/json")):
                    valid_headers = tuple(message["headers"])
            elif message["type"] == "http.response.body" and valid_headers is not None:
                body = message.get("body", b"")
                if not message.get("more_body") and 0 < len(body) <= 256 * 1024:
                    if not graphql or b'"errors"' not in body:
                        responses.set(key, (valid_headers, body))
                valid_headers = None
            await send(message)

        try:
            await self.app(scope, receive, store)
        finally:
            if first_reader:
                self._inflight.pop(key, None)
                event.set()
