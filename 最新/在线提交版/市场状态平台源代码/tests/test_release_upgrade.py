"""Model release integrity on tiny private fixtures. No actual broker or cloud object is used."""
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from pipeline import model_upgrade as mu
from pipeline.report_archive import report_bytes
from services.common.storage_adapters import _exchange_derived


def warehouse(db, candidate):
    with closing(sqlite3.connect(db)) as c, c:
        c.executescript("""
            CREATE TABLE sys_user(name TEXT);
            CREATE TABLE alert_event(msg TEXT);
            CREATE TABLE dwd_news_sample(news_id INTEGER,sentiment_score REAL);
            CREATE TABLE dwd_tech_sample(tweet_id INTEGER,sentiment_score REAL);
            CREATE TABLE dws_sentiment_daily(source_type TEXT, score REAL);
            CREATE TABLE dws_daily_features(feature_code TEXT, feature_value REAL);
            CREATE TABLE ads_market_regime(trade_date TEXT, dataset_split TEXT);
            CREATE TABLE ads_quadrant_daily(trade_date TEXT, dataset_split TEXT);
            CREATE TABLE ads_model_diagnostics(diag_key TEXT PRIMARY KEY, payload_json TEXT, updated_at TEXT);
            CREATE TABLE meta_feature(feature_code TEXT PRIMARY KEY,feature_name TEXT, feature_group TEXT,
                formula_desc TEXT,importance_score REAL,updated_at TEXT,version TEXT DEFAULT 'v1');
            INSERT INTO dwd_news_sample VALUES (1, 0);
            INSERT INTO dwd_tech_sample VALUES (1, 0);
            INSERT INTO meta_feature(feature_code) VALUES ('custom');
        """)
        for table in mu._INPUTS:
            c.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY,news_id INTEGER,tweet_id INTEGER,title TEXT,sentiment_score REAL)")
            c.execute(f"INSERT INTO {table} VALUES (?,?,?,'same input',?)",
                      (1 if candidate else 11,1,1,.4 if candidate else .1))
        value = "staging" if candidate else "original"
        c.execute("INSERT INTO sys_user VALUES (?)",(value,))
        c.execute("INSERT INTO alert_event VALUES (?)",(value,))
        if candidate:
            c.executescript("""
                INSERT INTO meta_feature(feature_code) VALUES ('momentum');
                INSERT INTO dws_daily_features VALUES ('momentum',.9);
                INSERT INTO dws_sentiment_daily VALUES ('news',.4);
                INSERT INTO ads_market_regime VALUES ('2026-04-30','test');
                INSERT INTO ads_quadrant_daily VALUES ('2026-04-30','test');
                CREATE TABLE ads_fusion_signal(trade_date TEXT PRIMARY KEY,stress_score REAL,calculation_version TEXT);
            """)
            c.execute("INSERT INTO ads_fusion_signal VALUES ('2026-04-30',0.5,?)",(mu.VERSION,))
            for k,v in {
                "backtest":dict(version=mu.VERSION),
                "quadrant":dict(calculation_version=mu.VERSION),
                "multimodal_ablation":dict(calculation_version=mu.VERSION,as_of="2026-04-30",signal_from="2026-04-30",signal_days=1),
            }.items():
                c.execute("INSERT INTO ads_model_diagnostics VALUES (?,?,'2026-12-27')",(k,json.dumps(v)))


@pytest.fixture
def pair(tmp_path):
    a,b = tmp_path/"old.db",tmp_path/"ready.db"
    warehouse(a,False)
    warehouse(b,True)
    return a,b


def test_model_refresh_is_idempotent_and_preserves_business_tables(pair):
    a,b = pair
    assert not mu.is_current(a) and mu.is_current(b)
    assert mu.refresh_models(a,b)
    assert mu.is_current(a)
    assert not mu.refresh_models(a,b)
    with closing(sqlite3.connect(a)) as c:
        for table in ("sys_user","alert_event"):
            assert c.execute(f"SELECT * FROM {table}").fetchall()==[("original",)]
        assert c.execute("SELECT id,sentiment_score FROM dwd_news_full").fetchone()==(11,.4)
        assert c.execute("SELECT COUNT(*) FROM meta_feature").fetchone()[0]==2


def test_different_input_or_invalid_dates_are_rejected(pair):
    a,b = pair
    with closing(sqlite3.connect(b)) as c, c:
        c.execute("UPDATE dwd_news_full SET title='revised'")
    with pytest.raises(ValueError,match="Input rows differ"):
        mu.publish_models(a,b)
    with closing(sqlite3.connect(b)) as c, c:
        c.execute("UPDATE ads_market_regime SET trade_date='2026-04-29'")
    assert not mu.is_current(b)
    with pytest.raises(ValueError,match="Candidate is incomplete"):
        mu.publish_models(a,b)
    assert not mu.is_current(a)


def test_failure_after_partial_merge_rolls_back_data_and_schema(pair):
    a,b = pair
    with closing(sqlite3.connect(a)) as c, c:
        c.execute("""CREATE TRIGGER fail_write BEFORE INSERT ON ads_model_diagnostics
                    BEGIN SELECT RAISE(ABORT, 'injected write failure'); END""")
    with pytest.raises(sqlite3.IntegrityError,match="injected"):
        mu.publish_models(a,b)
    with closing(sqlite3.connect(a)) as c:
        assert c.execute("SELECT sentiment_score FROM dwd_news_full").fetchone()[0]==.1
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='ads_fusion_signal'").fetchone()
        assert not c.execute("SELECT * FROM ads_market_regime").fetchone()


def test_verified_report_recovery(tmp_path):
    data="完整研报".encode()
    key="2026-01-01_"+hashlib.sha256(data).hexdigest()[:10]+".md"
    archive=tmp_path/"reports.zip"
    (tmp_path/key).write_bytes(b"incomplete")
    with ZipFile(archive,"w") as z:
        z.writestr("dir/field.md",data)
    assert dict(report_bytes([key],tmp_path,archive))=={key:data}
    with pytest.raises(RuntimeError):
        dict(report_bytes([key],tmp_path,tmp_path/"missing.zip"))
    with pytest.raises(ValueError):
        dict(report_bytes(["../"+key],tmp_path,archive))
    (tmp_path/key).write_bytes(data)
    assert dict(report_bytes([key],tmp_path,tmp_path/"missing.zip"))=={key:data}


@pytest.mark.parametrize("ready",[True,False])
def test_derived_tables_are_checked_before_exchange(ready):
    commands=[]
    fake=SimpleNamespace(command=commands.append,insert=lambda *a,**k:None,
                         query=lambda _:SimpleNamespace(result_rows=[(int(ready),)]))
    if ready:
        assert _exchange_derived(fake,"ads_market_regime",[("2026-04-30",)],["trade_date"])==1
    else:
        with pytest.raises(RuntimeError):
            _exchange_derived(fake,"ads_market_regime",[("2026-04-30",)],["trade_date"])
    assert any(cmd.startswith("EXCHANGE") for cmd in commands)==ready
    assert "TRUNCATE TABLE IF EXISTS ads_market_regime" not in commands
    assert commands[-1].startswith("DROP TABLE IF EXISTS ads_market_regime_refresh_")
    with pytest.raises(ValueError):
        _exchange_derived(fake,"dwd_asset_price",[(1,)],["x"])


def test_retry_failed_mirrors_without_republishing_users(pair,monkeypatch):
    pytest.importorskip("kafka")
    from pipeline import bootstrap
    from services.common import storage_adapters as adapters

    a,b=pair
    sent=[]
    monkeypatch.setattr(adapters,"mysql_execute",lambda sql,row: sent.append(sql) or 1)
    monkeypatch.setattr(adapters,"sync_prices_to_clickhouse",lambda *a,**k: {"synced":False})
    with pytest.raises(RuntimeError,match="synchronize model"):
        bootstrap.refresh_existing(a,b)
    assert mu.is_current(a)
    def mirror(rows,db,model_only):
        assert not rows and model_only
        return {"synced":True,"tables":dict(dws_sentiment_daily=1,dws_daily_features=1,ads_market_regime=1,ads_quadrant_daily=1)}
    monkeypatch.setattr(adapters,"sync_prices_to_clickhouse",mirror)
    bootstrap.refresh_existing(a,b)
    bootstrap.refresh_existing(a,b)
    assert len(sent)==2 and all("INSERT INTO meta_feature" in sql for sql in sent)


def test_report_objects_accept_only_matching_bytes_and_recover_batches(tmp_path, monkeypatch):
    from services.common import storage_adapters as storage
    from io import BytesIO

    keys = {f"2026-01-0{n}_"+hashlib.sha256(raw).hexdigest()[:10]+".md":raw
            for n,raw in enumerate((b"primary", b"mirror", b"archive", b"absent"),1)}
    a,b,c,d = list(keys)
    archive = tmp_path/"reports.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("arbitrary/name.md", keys[c])
    (tmp_path/b).write_bytes(keys[b])
    (tmp_path/c).write_bytes(b"bad mirror")
    class Response(BytesIO):
        def release_conn(self):
            pass
    class Client:
        def get_object(self, bucket, key):
            return Response(keys[a] if key == a else b"bad object")
    monkeypatch.setattr(storage, "_get_minio_client", lambda: Client())
    assert storage.read_report_objects(keys, tmp_path, archive) == {
        a: "primary", b: "mirror", c: "archive"
    }
    with pytest.raises(ValueError):
        storage.read_report_objects(["../"+a], tmp_path, archive)
    monkeypatch.setattr(storage, "_get_minio_client", lambda: None)
    archive.write_bytes(b"unreadable")
    assert storage.read_report_objects(keys, tmp_path, archive) == {b: "mirror"}


def test_report_preview_is_not_billed_as_full_markdown(tmp_path, monkeypatch):
    from services.data_service import main as ds

    path = tmp_path/"reports.db"
    with closing(sqlite3.connect(path)) as c, c:
        c.execute("CREATE TABLE dwd_research_reports(id INT,object_key TEXT,topics_json TEXT,summary_preview TEXT)")
        c.execute("INSERT INTO dwd_research_reports VALUES (1,'mock.md','[]','preview')")
    monkeypatch.setattr(ds, "DB_PATH", path)
    monkeypatch.setattr(ds, "read_report_object", lambda key, mirror: None)
    data = ds.get_report_detail(1)
    assert data["summary_preview"] == "preview"
    assert data["full_text_available"] is False and not data["content_markdown"]
    monkeypatch.setattr(ds, "read_report_object", lambda key, mirror: "full report")
    data = ds.get_report_detail(1)
    assert data["full_text_available"] is True and data["content_markdown"] == "full report"


def test_report_pagination_and_topics_cover_all_matches():
    import json
    from collections import Counter
    from contextlib import closing
    import sqlite3
    from pipeline.database import DB_PATH
    from fastapi.testclient import TestClient
    from services.api_gateway.main import app

    with closing(sqlite3.connect(DB_PATH.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        rows = c.execute("SELECT id,topics_json FROM dwd_research_reports ORDER BY report_date DESC,id DESC").fetchall()
    assert len(rows)==1000
    topics = Counter(topic for _, raw in rows for topic in set(json.loads(raw or "[]")))
    client = TestClient(app)
    path = "/api/v1/data/reports"
    seen = []
    for page in range(1,21):
        result = client.get(path, params={"page_size":50, "page":page}).json()
        assert result["topic_counts"] == dict(topics)
        assert result["total"] == 1000 and result["page"] == page
        assert len(result["items"]) == 50
        seen.extend(item["id"] for item in result["items"])
    assert seen == [key for key,_ in rows]
    assert client.get(path,params={"page":21}).json()["items"] == []
    assert len(client.get(path, params={"limit":5}).json()["items"]) == 5
    for bad in [{"page":0}, {"limit":-1}, {"page_size":201}]:
        assert client.get(path, params=bad).status_code == 422
