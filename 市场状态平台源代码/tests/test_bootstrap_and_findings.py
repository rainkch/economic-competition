"""Raw-data bootstrap ordering and measured (not hard-coded) ablation metrics."""
import pytest

pytest.importorskip("kafka")

from pipeline import bootstrap
from pipeline.multimodal_ablation import apply_measured_findings


def test_raw_bootstrap_mirrors_after_models_are_built(tmp_path, monkeypatch):
    import pipeline.feature_regime as fr
    import pipeline.ingest_all as ing
    import pipeline.multimodal_ablation as ab
    import pipeline.quadrant_state as qs

    calls = []
    ok = {"mysql_mirror": {"synced": True}, "clickhouse_mirror": {"synced": True}}
    (tmp_path / "目标资产价格变量").mkdir()
    monkeypatch.setattr(bootstrap, "RAW_DIR", tmp_path)
    monkeypatch.setattr(bootstrap, "DB_PATH", tmp_path / "no_seed_here.db")
    monkeypatch.setattr(ing, "run_full_ingestion", lambda db_path: calls.append("ingest") or ok)
    monkeypatch.setattr(fr, "run_feature_and_regime_pipeline", lambda db_path: calls.append("features"))
    monkeypatch.setattr(qs, "rebuild", lambda db: calls.append("quadrant"))
    monkeypatch.setattr(ab, "run_multimodal_ablation_pipeline", lambda db_path: calls.append("ablation"))
    monkeypatch.setattr(ing, "mirror_warehouse", lambda db: calls.append("mirror") or ok)
    monkeypatch.setattr(bootstrap, "ensure_reports", lambda db: calls.append("reports"))

    class _Cur:
        def execute(self, _sql):
            return self

        def fetchone(self):
            return (1, "2026-04-30")

    class _Ctx:
        def __enter__(self):
            return _Cur()

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(bootstrap, "db_cursor", lambda db: _Ctx())
    bootstrap.initialize(tmp_path / "w.db")
    assert calls == ["ingest", "features", "quadrant", "ablation", "mirror", "reports"]


def test_findings_quote_measured_auc_only():
    def row(code, auc):
        return {"code": code, "oos_auc": auc, "top25_precision_pct": 28.0, "top25_lift": 1.5}

    codes = ("EARLY_LR", "EARLY_GBDT", "M1_PRICE", "M1_M3_CAL", "M4_OLD_1D", "M4_REGEX_6D", "M4_NEW_6D", "M1_M5_FULL")
    payload = {
        "ablation_full_oos": [row(c, 0.5 + i / 100) for i, c in enumerate(codes)],
        "ablation_rich_overlap": [row("M1_M5_FULL", 0.61)],
        "standalone_text_oos_auc": 0.63,
        "dataset_utility": [{"id": "M4", "unique_value": "0.6221"}, {"id": "M5", "unique_value": "0.5610"}],
        "nlp_paradigm_benchmark": [{"paradigm": "6. x", "system_oos_auc": 0.6221}],
    }
    out = apply_measured_findings(payload)
    text = str(out["dataset_utility"]) + str(out["key_findings"])
    assert "0.6221" not in text and "0.5610" not in text and "0.5700" in text
    # The final text method is M4. The overall five-input score includes M5.
    assert out["nlp_paradigm_benchmark"][0]["system_oos_auc"] == pytest.approx(0.56)
    assert out["fusion_oos_auc"] == pytest.approx(0.57)


def test_lineage_is_table_level_and_layers_match_names():
    from pipeline.ingest_all import LINEAGE_EDGES
    from services.data_service.main import _current_lineage

    order = ["RAW", "DWD", "DWS", "ADS", "API"]
    for src, src_layer, dst, dst_layer, _ in LINEAGE_EDGES:
        assert order.index(src_layer) <= order.index(dst_layer)
        for name, layer in ((src, src_layer), (dst, dst_layer)):
            if name[:4] in ("dwd_", "dws_", "ads_"):
                assert name[:3].upper() == layer
    dwd = {e[2] for e in LINEAGE_EDGES if e[3] == "DWD"}
    assert dwd == {e[0] for e in LINEAGE_EDGES if e[1] == "DWD"}  # every detail table feeds something
    stale = [{"target_node": "ads_market_regime"}]
    assert len(_current_lineage(stale)) == len(LINEAGE_EDGES)


def test_ack_events_updates_a_whole_run(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from pipeline.database import db_cursor, init_database
    from services.alert_service import main as alert_svc

    db = tmp_path / "ack.db"
    init_database(db)
    monkeypatch.setattr(alert_svc, "DB_PATH", db)
    monkeypatch.setattr(alert_svc, "is_docker_mode", lambda: False)
    with db_cursor(db) as cur:
        cur.executemany(
            "INSERT INTO alert_event (id, rule_code, trade_date, severity, title, detail_json) VALUES (?, 'R', ?, 'INFO', 't', '{}')",
            [(1, "2026-01-01"), (2, "2026-01-02"), (3, "2026-01-03")],
        )
    assert alert_svc.ack_events(alert_svc.EventAckRequest(ids=[1, 2, 2]))["count"] == 2
    with db_cursor(db) as cur:
        assert [r[0] for r in cur.execute("SELECT acknowledged FROM alert_event ORDER BY id")] == [1, 1, 0]
    with pytest.raises(HTTPException):
        alert_svc.ack_events(alert_svc.EventAckRequest(ids=[99]))
