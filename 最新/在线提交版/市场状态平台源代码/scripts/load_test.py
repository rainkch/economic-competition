"""Measure complete HTTP responses with one persistent connection per simulated user."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gzip
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import math
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

GRAPHQL_QUERY = "{ currentRegime { tradeDate regimeLabel confidence } }"
ENDPOINTS = [
    ("GET", "/api/v1/regimes/current", None),
    ("GET", "/api/v1/data/overview", None),
    ("GET", "/api/v1/data/assets", None),
    ("GET", "/api/v1/features/diagnostics", None),
    ("POST", "/graphql", {"query": GRAPHQL_QUERY}),
]
TARGET_MS = 50


def request(conn, request_spec):
    method, path, body = request_spec
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept-Encoding": "gzip"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    started = time.perf_counter()
    try:
        conn.request(method, path, payload, headers)
        response = conn.getresponse()
        content = response.read()
        if response.getheader("Content-Encoding") == "gzip":
            content = gzip.decompress(content)
    except (OSError, HTTPException) as exc:
        conn.close()
        return path, type(exc).__name__, None, None

    elapsed_ms = (time.perf_counter() - started) * 1000
    status = str(response.status)
    if status == "200" and path == "/graphql":
        try:
            result = json.loads(content)
            if result.get("errors") or not (result.get("data") or {}).get("currentRegime"):
                status = "GraphQL error"
        except (ValueError, AttributeError):
            status = "Invalid GraphQL response"

    timing = response.getheader("X-Response-Time-Ms")
    return path, status, elapsed_ms, float(timing) if timing is not None else None


def percentile(values, quantile):
    if not values:
        return None
    return sorted(values)[math.ceil(len(values) * quantile) - 1]


def summarize(rows):
    successes = [row for row in rows if row[1] == "200"]
    client = [row[2] for row in successes]
    server = [row[3] for row in successes if row[3] is not None]
    return {
        "status": dict(Counter(row[1] for row in rows)),
        "ok": len(successes),
        "total": len(rows),
        "under_target": sum(value < TARGET_MS for value in client),
        "client_p50": percentile(client, 0.50),
        "client_p95": percentile(client, 0.95),
        "client_p99": percentile(client, 0.99),
        "server_p95": percentile(server, 0.95),
    }


def run_benchmark(base_url, users, rounds, interval_ms):
    target = urlsplit(base_url)
    connection = HTTPSConnection if target.scheme == "https" else HTTPConnection
    started = None

    def start_clock():
        nonlocal started
        started = time.perf_counter()

    gate = threading.Barrier(users, action=start_clock, timeout=45)

    def user(index):
        conn = connection(target.hostname, target.port, timeout=10)
        try:
            warmup = request(conn, ENDPOINTS[index % len(ENDPOINTS)])
            gate.wait()
            rows = []
            for step in range(rounds):
                due = started + step * interval_ms / 1000
                wait = due - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                rows.append(request(conn, ENDPOINTS[(index + step) % len(ENDPOINTS)]))
            return warmup, rows
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=users) as pool:
        groups = list(pool.map(user, range(users)))

    rows = [row for _, group in groups for row in group]
    warmup = Counter(sample[1] for sample, _ in groups)
    endpoints = {
        path: summarize([row for row in rows if row[0] == path])
        for _, path, _ in ENDPOINTS
    }
    overall = summarize(rows)
    passed = users > 100 and warmup == {"200": users} and all(
        stats["total"] > 0 and stats["ok"] == stats["total"] and stats["client_p95"] < TARGET_MS
        for stats in [overall, *endpoints.values()]
    )

    # Probe WebSocket handshake + initial heartbeat latency & fetch server /metrics snapshot
    ws_probe = {"supported": False}
    try:
        import asyncio
        import websockets

        ws_scheme = "wss" if target.scheme == "https" else "ws"
        ws_url = f"{ws_scheme}://{target.netloc}/ws/realtime"

        async def _ws_check():
            t0 = time.perf_counter()
            async with websockets.connect(ws_url, open_timeout=5) as ws:
                msg = await asyncio.wait_for(ws.recv(), timeout=5)
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return {"supported": True, "connect_and_first_msg_ms": ms, "first_msg_type": json.loads(msg).get("type")}

        ws_probe = asyncio.run(_ws_check())
    except Exception as exc:
        ws_probe = {"supported": False, "error": str(exc)}

    server_metrics = {}
    try:
        mconn = connection(target.hostname, target.port, timeout=5)
        mconn.request("GET", "/metrics")
        mresp = mconn.getresponse()
        if mresp.status == 200:
            server_metrics = json.loads(mresp.read())
        mconn.close()
    except Exception:
        pass

    return {
        "url": base_url,
        "users": users,
        "rounds_per_user": rounds,
        "interval_ms": interval_ms,
        "target_ms": TARGET_MS,
        "warmup_status": dict(warmup),
        "passed": passed,
        "overall": overall,
        "endpoints": endpoints,
        "websocket_probe": ws_probe,
        "server_metrics": server_metrics,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3100")
    parser.add_argument("--users", type=int, default=120)
    parser.add_argument("--rounds", type=int, default=66)
    parser.add_argument("--interval-ms", type=int, default=1000, help="0 sends the next request immediately")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    target = urlsplit(args.url)
    if target.scheme not in {"http", "https"} or not target.hostname or target.path not in {"", "/"}:
        parser.error("--url must be an HTTP(S) origin")
    if args.users < 1 or args.rounds < 1 or args.interval_ms < 0:
        parser.error("users and rounds must be positive and interval must be nonnegative")
    report = run_benchmark(args.url, args.users, args.rounds, args.interval_ms)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(0 if report["passed"] else 1)
