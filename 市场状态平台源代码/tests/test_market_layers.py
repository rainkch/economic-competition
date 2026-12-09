import pandas as pd
from fastapi.testclient import TestClient
from flink_jobs.realtime_feature_job import StreamingWindowFeatureEngine
from pipeline.market_layers import axis
from services.api_gateway.main import app


def test_publication_date_and_staleness():
    periods=pd.period_range("2024-01",periods=7,freq="M")
    releases=periods.to_timestamp(how="end").normalize()+pd.Timedelta(days=15)
    rows=pd.DataFrame({"release_date":releases,"period":periods.astype(str),"series":"ip","value":[.2]*7})
    days=pd.date_range("2024-04-13","2024-10-12")
    result=axis(rows,days,"ip")
    assert pd.isna(result.loc["2024-04-14","ip_score"])
    assert result.loc["2024-04-15","ip_direction"]==1
    assert result.loc["2024-04-15","ip_released"]==pd.Timestamp("2024-04-15")
    assert pd.isna(result.iloc[-1].ip_direction)


def test_cep_cooldown_per_asset(monkeypatch):
    now=[1000.]
    monkeypatch.setattr("flink_jobs.realtime_feature_job.time.time", lambda:now[0])
    engine=StreamingWindowFeatureEngine(vol_threshold=.001)
    def tick(asset,price):
        return engine.process_event({"asset_code":asset,"trade_date":"2026-04-30","value":price})["cep_alert"]
    for asset in ("A","B"):
        for px in [100,101,99,102,98]: tick(asset,px)
        assert tick(asset,103)
        assert tick(asset,97) is None
    now[0]+=300
    assert tick("A",104)


def test_macro_and_asset_public_interfaces():
    client=TestClient(app)
    res=client.get("/api/v1/regimes/macro")
    assert res.status_code==200
    info=res.json()
    assert len(info["last_five"])==5
    assert info["as_of"]>=info["official_end"]
    for row in info["last_five"]:
        for col in ("ip_released","cpi_released","cn_quote_date"):
            assert row[col] is None or row[col]<=row["date"]
    assert len(info["validation"]["transition_counts"])==4
    assert len(info["execution"]["comparison"])==12
    assets=client.get("/api/v1/data/asset-extensions").json()
    assert all(not value.get("series") or max(value["series"])==value["end"] for value in assets.values())

