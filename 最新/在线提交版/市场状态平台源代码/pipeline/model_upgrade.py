"""Versioned model refresh for an existing warehouse. No account or alert data is imported."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from pipeline.database import DB_PATH
from pipeline.portfolio import VERSION


def _readonly(db: Path, *, frozen=False):
    if not db.is_file():
        raise FileNotFoundError(db)
    path = db.resolve().as_uri() + "?mode=ro"
    if frozen:
        wal = Path(str(db) + "-wal")
        if wal.exists() and wal.stat().st_size:
            raise RuntimeError("Stop warehouse writes and checkpoint the seed before upgrading")
        path += "&immutable=1"
    return path


def validate(conn):
    """Refuse mixed versions, incomplete OOS series, missing feature definitions or mismatched dates."""
    data = {k: json.loads(v) for k, v in conn.execute(
        "SELECT diag_key, payload_json FROM ads_model_diagnostics "
        "WHERE diag_key IN ('quadrant','backtest','multimodal_ablation')"
    )}
    mm = data.get("multimodal_ablation", {})
    if (data.get("backtest", {}).get("version") != VERSION
            or data.get("quadrant", {}).get("calculation_version") != VERSION
            or mm.get("calculation_version") != VERSION):
        raise ValueError("A model or backtest is from a different calculation version")
    n, start, end, invalid = conn.execute(
        "SELECT COUNT(*),MIN(trade_date),MAX(trade_date),SUM(calculation_version<>? "
        "OR stress_score NOT BETWEEN 0 AND 1) FROM ads_fusion_signal", (VERSION,)
    ).fetchone()
    if (not n or invalid or n != mm.get("signal_days") or start != mm.get("signal_from")
            or end != mm.get("as_of")):
        raise ValueError("Fusion signals do not match their diagnostic series")
    for name in ("ads_quadrant_daily", "ads_market_regime"):
        counts = conn.execute(
            f"SELECT COUNT(*), COUNT(s.trade_date) FROM {name} AS m "
            "LEFT JOIN ads_fusion_signal AS s USING(trade_date) WHERE m.dataset_split='test'"
        ).fetchone()
        if tuple(counts) != (n, n):
            raise ValueError("Non-aligned OOS calendar: " + name)
    if conn.execute(
        "SELECT feature_code FROM dws_daily_features EXCEPT SELECT feature_code FROM meta_feature"
    ).fetchone() or not conn.execute("SELECT 1 FROM dws_daily_features LIMIT 1").fetchone():
        raise ValueError("Incomplete feature registry")


def is_current(db: Path, *, frozen=False):
    if not db.is_file():
        return False
    with closing(sqlite3.connect(_readonly(db, frozen=frozen), uri=True)) as conn:
        try:
            validate(conn)
        except (ValueError, sqlite3.OperationalError):
            return False
    return True


_TEXT = ("dwd_news_full", "dwd_tech_full", "dwd_wechat_articles", "dwd_research_reports")
_INPUTS = ("dwd_asset_price", "dwd_derived_indicator", "dwd_macro_calendar", *_TEXT)


def _match_inputs(conn):
    """Compare every source column; AUTOINCREMENT may differ by a constant after old imports."""
    offsets = {}
    for table in _INPUTS:
        a, first = conn.execute(f"SELECT COUNT(*), MIN(rowid) FROM main.{table}").fetchone()
        b, other = conn.execute(f"SELECT COUNT(*), MIN(rowid) FROM built.{table}").fetchone()
        if not a or a != b:
            raise ValueError("Input counts differ: " + table)
        offset = first - other
        cols = [r[1] for r in conn.execute(f"PRAGMA main.table_info({table})")
                if r[1] not in ("id", "sentiment_score", "topics_json")]
        equal = " AND ".join(f'd."{col}" IS s."{col}"' for col in cols)
        matches = conn.execute(
            f"SELECT COUNT(*) FROM built.{table} AS s CROSS JOIN main.{table} AS d "
            f"WHERE d.rowid = s.rowid + ? AND {equal}", (offset,)
        ).fetchone()[0]
        if matches != a:
            raise ValueError("Input rows differ; keep existing data and rebuild locally: " + table)
        offsets[table] = offset
    return offsets


def _align_scores(conn, offsets):
    # Transfer only derived scores. Preserve original texts, identifiers, tags and sample membership.
    for name in _TEXT:
        conn.execute(
            f"UPDATE main.{name} AS d SET sentiment_score=s.sentiment_score FROM built.{name} AS s "
            "WHERE d.rowid=s.rowid+? AND d.sentiment_score IS NOT s.sentiment_score", (offsets[name],)
        )
    for kind, key in (("news", "news_id"), ("tech", "tweet_id")):
        conn.execute(
            f"UPDATE main.dwd_{kind}_sample AS d SET sentiment_score=s.sentiment_score "
            f"FROM main.dwd_{kind}_full AS s WHERE s.{key}=d.{key} AND s.sentiment_score IS NOT d.sentiment_score"
        )
    conn.execute("DELETE FROM dws_sentiment_daily WHERE source_type IN ('news','tech_x','wechat','report')")
    conn.execute("INSERT INTO dws_sentiment_daily SELECT * FROM built.dws_sentiment_daily "
                 "WHERE source_type IN ('news','tech_x','wechat','report')")


def publish_models(target: Path, prepared: Path, *, frozen=False):
    """One local transaction. Refuse to import from a different raw universe."""
    if target.resolve() == prepared.resolve() or not target.is_file():
        raise ValueError("Expected two separate existing warehouses")
    if not is_current(prepared, frozen=frozen):
        raise ValueError("Candidate is incomplete")
    with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=rw", uri=True, timeout=30)) as conn:
        conn.execute("ATTACH DATABASE ? AS built", (_readonly(prepared, frozen=frozen),))
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            offsets = _match_inputs(conn)
            _align_scores(conn, offsets)
            conn.execute("CREATE TABLE IF NOT EXISTS main.ads_fusion_signal (trade_date TEXT PRIMARY KEY,"
                         "stress_score REAL NOT NULL CHECK(stress_score BETWEEN 0 AND 1),"
                         "calculation_version TEXT NOT NULL)")
            conn.execute("""CREATE TABLE IF NOT EXISTS main.ads_quadrant_daily (
                trade_date TEXT PRIMARY KEY,regime_id INTEGER,regime_label TEXT,
                prob_r0 REAL,prob_r1 REAL,prob_r2 REAL,prob_r3 REAL,confidence REAL,growth REAL,inflation REAL,
                growth_sign INTEGER,inflation_sign INTEGER,growth_inputs INTEGER,inflation_inputs INTEGER,
                dataset_split TEXT,model TEXT)""")
            for table in ("ads_market_regime", "ads_quadrant_daily", "ads_fusion_signal"):
                conn.execute(f"DELETE FROM main.{table}")
                conn.execute(f"INSERT INTO main.{table} SELECT * FROM built.{table}")
            conn.execute("DELETE FROM main.dws_daily_features WHERE feature_code IN "
                         "(SELECT DISTINCT feature_code FROM built.dws_daily_features)")
            conn.execute("INSERT INTO main.dws_daily_features SELECT * FROM built.dws_daily_features")
            conn.execute("""
                INSERT INTO main.meta_feature(feature_code,feature_name,feature_group,formula_desc,importance_score)
                SELECT feature_code,feature_name,feature_group,formula_desc,importance_score
                FROM built.meta_feature WHERE feature_code IN (SELECT DISTINCT feature_code FROM built.dws_daily_features)
                ON CONFLICT(feature_code) DO UPDATE SET feature_name=excluded.feature_name,
                  feature_group=excluded.feature_group,formula_desc=excluded.formula_desc,
                  importance_score=excluded.importance_score,updated_at=datetime('now')
            """)
            conn.execute("""
                INSERT INTO main.ads_model_diagnostics(diag_key,payload_json,updated_at)
                SELECT diag_key,payload_json,updated_at FROM built.ads_model_diagnostics WHERE 1
                ON CONFLICT(diag_key) DO UPDATE SET payload_json=excluded.payload_json,updated_at=excluded.updated_at
            """)
            validate(conn)
        conn.execute("DETACH DATABASE built")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def refresh_models(db: Path = DB_PATH, seed: Path | None = None):
    """A failed upgrade never replaces previously usable SQLite tables."""
    if is_current(db):
        return False
    if seed and seed.is_file() and is_current(seed, frozen=True):
        try:
            publish_models(db, seed, frozen=True)
            return True
        except ValueError as exc:
            print(f"[INIT] Separate warehouse, training on its own data: {exc}")
    from pipeline.feature_regime import run_feature_and_regime_pipeline
    from pipeline.multimodal_ablation import run_multimodal_ablation_pipeline

    with TemporaryDirectory(prefix="model-refresh-", dir=db.parent) as tmp:
        print("[INIT] Old model version. Preparing a separate warehouse copy for the upgrade.")
        work = Path(tmp) / "staged.db"
        with closing(sqlite3.connect(_readonly(db), uri=True)) as old, closing(sqlite3.connect(work)) as new:
            old.backup(new)
        print("[INIT] Recomputing features, regimes and backtests...")
        run_feature_and_regime_pipeline(db_path=work)
        print("[INIT] Recomputing multimodal signals...")
        run_multimodal_ablation_pipeline(db_path=work)
        print("[INIT] Validating and publishing model outputs...")
        publish_models(db, work)
    return True
