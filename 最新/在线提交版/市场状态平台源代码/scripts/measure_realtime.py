"""Measure real REST tick -> WebSocket receipt on an isolated loopback-only SQLite copy."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from datetime import datetime
import json
import math
import os
from pathlib import Path
import secrets
import socket
import sqlite3
from tempfile import TemporaryDirectory
import time

import httpx
import uvicorn
import websockets

ROOT = Path(__file__).resolve().parents[1]


async def run(count):
    from services.api_gateway.main import app, stream_engine
    from services.common import notifier
    from unittest.mock import patch

    samples = []
    with socket.socket() as sock, patch.object(notifier, "dispatch_alert_async") as delivery:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        service = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=port, access_log=False, log_level="error", timeout_graceful_shutdown=3))
        serving = asyncio.create_task(service.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(90):
                while not service.started:
                    if serving.done():
                        await serving
                        raise RuntimeError("Gateway failed to start")
                    await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                login = await client.post("/api/v1/auth/login",json={
                    "username":"admin", "password":os.environ["ADMIN_DEFAULT_PASSWORD"]})
                login.raise_for_status()
                headers={"Authorization":"Bearer "+login.json()["access_token"]}
                latest = (await client.get("/api/v1/system/release")).json()
                if not latest["aligned"]:
                    raise ValueError("Prepare the new warehouse before measuring pushes")
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws/realtime") as ws:
                    intro = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                    if intro["type"] != "regime_heartbeat":
                        raise RuntimeError("Missing initial heartbeat")
                    for k in range(count):
                        value=round(100 + k*.001, 4)
                        event={"trade_date":latest["as_of"],"asset_code":"BENCH.WS","value":value,"bar_freq":"tick"}
                        started=time.perf_counter_ns()
                        send=asyncio.create_task(client.post("/api/v1/alerts/stream/simulate",json=event,headers=headers))
                        try:
                            message=json.loads(await asyncio.wait_for(ws.recv(),timeout=5))
                            elapsed=(time.perf_counter_ns()-started)/1e6
                        finally:
                            response=await send
                            response.raise_for_status()
                        if (message.get("type")!="stream_tick" or message.get("asset_code")!="BENCH.WS"
                                or message.get("value")!=value or response.json().get("value")!=value):
                            raise RuntimeError(f"Unmatched tick at {k}")
                        samples.append(round(elapsed,4))
            if stream_engine.kafka is not None:
                raise RuntimeError("Expected local stream engine")
        finally:
            service.should_exit=True
            await serving
    values=sorted(samples)
    summary={"scope":"loopback HTTP POST through local stream engine to one WebSocket, no Kafka or Flink",
             "measured_at":datetime.now().astimezone().isoformat(timespec="seconds"),
             "heartbeat_excluded":True,"validated_messages":len(samples),"delivery_disabled":True,
             "notification_intents":delivery.call_count,"max_ms":max(samples),
             "under_100ms":sum(v<100 for v in samples)}
    summary.update({f"p{p}_ms":values[math.ceil(p*len(values)/100)-1] for p in (50,95,99)})
    return {"summary":summary,"samples_ms":samples}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",type=Path,default=Path(os.getenv("LOCAL_DB_PATH",ROOT/"data/warehouse/fintech_platform.db")))
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--count",type=int,default=300)
    args=parser.parse_args()
    if not 1 <= args.count <= 2000 or args.output.suffix.lower() != ".json":
        parser.error("select 1 to 2000 ticks and a JSON destination")
    with TemporaryDirectory(prefix="ws-check-") as directory:
        db=Path(directory)/"copy.db"
        with closing(sqlite3.connect(args.source.resolve().as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(db)) as dest:
            src.backup(dest)
            if dest.execute("SELECT 1 FROM sqlite_master WHERE name='alert_feishu_target'").fetchone():
                dest.execute("DELETE FROM alert_feishu_target")
            dest.commit()
        os.environ.update(LOCAL_DB_PATH=str(db),STORAGE_MODE="local",API_GATEWAY_READ_REPLICA="0",
                          ADMIN_DEFAULT_PASSWORD=secrets.token_urlsafe(28),JWT_SECRET=secrets.token_urlsafe(40),
                          FEISHU_WEBHOOK_URL="",FEISHU_WEBHOOK_SECRET="",REDIS_HOST="",
                          API_RATE_LIMIT_PER_MIN="6000",NO_PROXY="127.0.0.1,localhost")
        result=asyncio.run(run(args.count))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(result["summary"])


if __name__=="__main__":
    main()
