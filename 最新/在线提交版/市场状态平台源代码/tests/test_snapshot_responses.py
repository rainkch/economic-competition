"""Only validated, public responses participate in the short gateway cache."""
import asyncio
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient
import pytest
from services.api_gateway import main as gw
from services.api_gateway import snapshot_cache as sc
from services.common.security import LocalTTLCache


def test_graphql_accepts_only_public_read_roots():
    for body in [b'{"query":"{ currentRegime { regimeLabel } }"}',
                 b'{"query":"{ assets { assetName } }"}']:
        assert sc.public_graphql(body)
    for body in [b'{"query":"{ recentAlerts { title } }"}',
                 b'{"query":"{ currentRegime: recentAlerts { title } }"}',
                 b'{"query":"mutation { currentRegime { regimeLabel } }"}',
                 b'{"query":"query A { assets { assetName } } query B { assets { assetName } }"}',
                 b'{"query":"invalid"}', b'null', b'[]']:
        assert not sc.public_graphql(body)


def test_cache_isolation_conditional_errors_and_credentials(monkeypatch):
    monkeypatch.setattr(sc, "responses", LocalTTLCache(maxsize=8, use_redis=False))
    app = FastAPI()
    app.add_middleware(sc.SnapshotResponses)
    calls = []

    @app.get("/api/v1/regimes/current")
    def current(model: str="2x2"):
        calls.append(model)
        return JSONResponse({"model": model,"count": len(calls)}, status_code=503 if model=="err" else 200)

    @app.post("/graphql")
    async def bad_query():
        calls.append("graphql")
        return {"errors":[{"message":"sample"}]}

    with TestClient(app) as c:
        url="/api/v1/regimes/current"
        assert c.get(url).json()==c.get(url).json()
        assert calls==["2x2"]
        assert c.get(url+"?model=gmm").json()["model"]=="gmm"
        for header in ("Authorization", "Cookie", "If-None-Match", "Cache-Control"):
            assert c.get(url, headers={header:"test"}).json()["count"]>1
        assert len(calls)==6
        for _ in range(2):
            assert c.get(url+"?model=err").status_code == 503
            assert "errors" in c.post("/graphql",json={"query":"{ assets { assetName } }"}).json()
        assert calls.count("err")==calls.count("graphql")==2


def test_response_cache_keeps_admission_and_model_selection(monkeypatch):
    from services.common.security import SlidingWindowRateLimiter
    monkeypatch.setattr(gw, "limiter", SlidingWindowRateLimiter(max_requests=3))
    monkeypatch.setattr(gw, "_SHARED_READ", False)
    with TestClient(gw.app) as c:
        path="/api/v1/regimes/current"
        a,b = c.get(path),c.get(path)
        assert a.status_code == b.status_code == 200
        assert a.json() == b.json()
        assert "x-response-time-ms" in b.headers
        assert c.get(path + "?model=gmm").json()["model"]=="gmm"
        assert c.get(path).status_code==429


def test_last_success_is_timed_and_explicit(monkeypatch):
    monkeypatch.setattr(gw,"_last_success",LocalTTLCache(maxsize=8,use_redis=False))
    monkeypatch.setattr(gw,"_retry_after",LocalTTLCache(maxsize=8,use_redis=False))
    calls=[]
    async def ok():
        return Response(b'{"count":17}',media_type="application/json")
    async def slow():
        calls.append(1)
        raise asyncio.TimeoutError
    async def check():
        await gw._refresh_snapshot("a",ok)
        for _ in range(2):
            resp=await gw._refresh_snapshot("a",slow)
            assert resp.body==b'{"count":17}'
            assert "x-snapshot-age" in resp.headers
            assert resp.headers["cache-control"]=="no-store"
        assert len(calls)==1
        for _ in range(3):
            with pytest.raises(gw.HTTPException) as e:
                await gw._refresh_snapshot("b",slow)
            assert e.value.status_code==503
        assert len(calls)==2  # waiters without a previous success also share the cooldown
    asyncio.run(check())


def test_gzip_honors_declared_quality():
    assert gw._accepts_gzip("br, gzip;q=1.0")
    assert not gw._accepts_gzip("gzip;q=0,identity")
    assert not gw._accepts_gzip("gzip;q=bad")

def test_expired_success_is_never_reused(monkeypatch):
    from types import SimpleNamespace
    from services.common import security

    clock = [1.0]
    monkeypatch.setattr(security, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(gw, "_last_success", LocalTTLCache(maxsize=8, default_ttl=300, use_redis=False))
    monkeypatch.setattr(gw, "_retry_after", LocalTTLCache(maxsize=8, default_ttl=3, use_redis=False))

    async def ok():
        return Response(b"{}")

    async def slow():
        raise asyncio.TimeoutError

    async def check():
        await gw._refresh_snapshot("demo", ok)
        clock[0] += 301
        with pytest.raises(gw.HTTPException) as e:
            await gw._refresh_snapshot("demo", slow)
        assert e.value.status_code == 503
        clock[0] += 4
        assert (await gw._refresh_snapshot("demo", ok)).status_code == 200

    asyncio.run(check())


def test_miss_fan_in_and_private_responses(monkeypatch):
    import httpx
    monkeypatch.setattr(sc, "responses", LocalTTLCache(maxsize=8, use_redis=False))
    api=FastAPI()
    api.add_middleware(sc.SnapshotResponses)
    calls=[]

    @api.get("/api/v1/data/assets")
    async def assets(private: bool=False):
        calls.append(private)
        await asyncio.sleep(.02)
        return JSONResponse({"rows":2},headers={"Cache-Control":"private"} if private else {})

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api),base_url="http://localhost") as c:
            responses=await asyncio.gather(*(c.get("/api/v1/data/assets") for _ in range(32)))
            assert all(r.json()=={"rows":2} for r in responses) and calls==[False]
            await asyncio.gather(*(c.get("/api/v1/data/assets?private=true") for _ in range(8)))
            assert calls.count(True)==8
    asyncio.run(check())


def test_local_snapshot_returns_before_external_refresh_finishes(monkeypatch):
    monkeypatch.setattr(gw, "json_cache", LocalTTLCache(maxsize=8, use_redis=False))
    monkeypatch.setattr(gw, "_compute_equity_fng_sync", lambda: {"cn":{"latest_value":40}})

    async def check():
        release = asyncio.Event()
        calls = []
        async def slow():
            calls.append(1)
            await release.wait()
            return {"fng_markets":{"cn":{"latest_value":41}}, "sources":[]}
        monkeypatch.setattr(gw, "fetch_external_alt_data", slow)
        a,b=await asyncio.gather(gw.gw_external_alt_data(True),gw.gw_external_alt_data(True))
        assert a["pending"] and b["pending"] and a["fng_markets"]["cn"]["latest_value"]==40
        release.set()
        final=await gw.gw_external_alt_data()
        assert final["fng_markets"]["cn"]["latest_value"]==41 and len(calls)==1
    asyncio.run(check())


def test_runtime_metadata_and_quality_boundaries():
    from services.data_service.main import get_data_quality
    info = gw.system_release()
    assert info["aligned"] and info["signal_days"]==1581 and info["features"]>=23
    summary = get_data_quality()["summary"]
    assert summary["accepted_reference_rows"]==40
    assert summary["accepted_business_rows"]==1733495
    assert summary["total_accepted_rows"]+summary["total_quarantined_rows"]==summary["total_input_rows"]
    assert summary["overall_completeness_pct"]<100
