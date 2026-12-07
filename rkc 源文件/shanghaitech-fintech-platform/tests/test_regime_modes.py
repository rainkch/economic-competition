import numpy as np
from fastapi.testclient import TestClient
from pipeline.quadrant_state import classify,evidence,WEIGHTS
from services.api_gateway.main import app

client=TestClient(app)


def test_tied_probabilities_cannot_reset_quadrant():
    assert evidence(0,0)==[.25]*4
    for signs,k in [((1,-1),0),((1,1),1),((-1,1),2),((-1,-1),3)]:
        assert classify(0,0,signs)==(k,signs)
    assert classify(0,0,(None,None))[0] is None
    assert classify(.49,-.49,(-1,1))[0]==2


def test_modes_and_cache_isolation():
    for mode in ("2x2","gmm","2x2"):
        row=client.get("/api/v1/regimes/current",params={"model":mode}).json()
        assert row["model"]==mode
        hist=client.get("/api/v1/regimes/history",params={"model":mode,"start_date":row["trade_date"],"limit":1}).json()
        assert hist[0]["regime_label"]==row["regime_label"]
        data=client.post("/graphql",json={"query":'{ currentRegime(model:"'+mode+'") { regimeLabel } }'}).json()
        assert data["data"]["currentRegime"]["regimeLabel"]==row["regime_label"]
    assert client.get("/api/v1/regimes/current?model=oops").status_code==422
    rows=client.get("/api/v1/regimes/export.csv?model=2x2").text.splitlines()
    assert len(rows)==6553


def test_scenarios_alerts_and_evidence():
    for k,(g,i) in enumerate([(2,-2),(2,2),(-2,2),(-2,-2)]):
        resp=client.post("/api/v1/regimes/simulate",json={"model":"2x2","overrides":{"growth":g,"inflation":i}}).json()
        assert resp["predicted_regime_id"]==k
        assert np.allclose(list(resp["recommended_allocation_pct"].values()),np.array(WEIGHTS[k])*100)
    assert client.post("/api/v1/regimes/simulate",json={"model":"2x2","overrides":{"spx_vol20":.5}}).status_code==400
    for mode,want,excluded in [("2x2","R_QUADRANT_STAGFLATION","R_REGIME_RISK_OFF"),("gmm","R_REGIME_RISK_OFF","R_QUADRANT_STAGFLATION")]:
        names={r["rule_code"] for r in client.get("/api/v1/alerts/rules?model="+mode).json()}
        assert want in names and excluded not in names
        assert not any(r["rule_code"]==excluded for r in client.get("/api/v1/alerts/events?model="+mode).json())
    dg=client.get("/api/v1/features/diagnostics").json()["quadrant"]
    assert sum(x["days"] for x in dg["profiles"])==dg["rows"]
    for x in dg["alert_validation"].values():
        assert abs((x["hits"]/x["triggers"])/x["base_rate"]-x["lift"])<.002

