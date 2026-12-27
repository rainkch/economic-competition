"""Data Microservice (port 8001): Unified 5-Source Data Query (MySQL/ClickHouse/MinIO/FTS5), Quality (Completeness/Consistency/Timeliness), Lineage & Data Permissions."""
from __future__ import annotations

from datetime import date
from threading import Lock
from time import monotonic
import json
from typing import Annotated, Any, Dict, List, Optional

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Query
from services.common.security import resolve_data_role
from pydantic import BaseModel

from pipeline.cleaner_core import clean_series
from pipeline.source_inventory import physical_source
from pipeline.database import DB_PATH, MINIO_MIRROR_DIR, get_connection
from pipeline.ingest_all import LINEAGE_EDGES
from services.common.storage_adapters import (
    clickhouse_query_all,
    is_docker_mode,
    mysql_query_all,
    read_report_object,
    read_report_objects,
)

app = FastAPI(title="Market Regime Data Service", version="1.2.0")


def _rows_to_dicts(rows) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "data-service", "docker_distributed": is_docker_mode()}


_overview_lock = Lock()
_overview_snapshot = None


@app.get("/overview")
def dataset_overview() -> Dict[str, Any]:
    """Collapse simultaneous requests from multiple read workers at L1 expiry."""
    global _overview_snapshot
    if not is_docker_mode():
        return _compute_overview()
    with _overview_lock:
        if _overview_snapshot is not None:
            expires, value = _overview_snapshot
            if expires > monotonic():
                return value
        value = _compute_overview()
        if "storage_engine" in value:
            _overview_snapshot = (monotonic() + 5, value)
        return value


def _compute_overview() -> Dict[str, Any]:
    # Prefer distributed MySQL + ClickHouse counts in docker mode, seamlessly backed by local FTS5 corpus counts
    ch_counts = None
    my_assets = None
    my_dq = None
    if is_docker_mode():
        my_assets = mysql_query_all("SELECT COUNT(*) AS cnt FROM dim_asset WHERE is_deleted = 0")
        my_dq = mysql_query_all(
            "SELECT COUNT(*) AS files, COALESCE(AVG(completeness_pct), 100.0) AS avg_comp FROM dq_audit_report WHERE is_deleted = 0"
        )
        ch_counts = clickhouse_query_all(
            """
            SELECT
                (SELECT count() FROM dwd_asset_price FINAL) AS asset_price_rows,
                (SELECT uniqExact(sheet_name) FROM dwd_derived_indicator FINAL) AS derived_sheets,
                (SELECT count() FROM dwd_derived_indicator FINAL) AS derived_rows,
                (SELECT count() FROM dwd_macro_calendar) AS macro_calendar_rows,
                (SELECT count() FROM dws_sentiment_daily FINAL) AS sentiment_daily_rows,
                (SELECT coalesce(sum(doc_count), 0) FROM dws_sentiment_daily FINAL WHERE source_type = 'news') AS news_total_scanned,
                (SELECT coalesce(sum(doc_count), 0) FROM dws_sentiment_daily FINAL WHERE source_type = 'tech_x') AS tech_total_scanned
            """
        )

    conn = get_connection(DB_PATH)
    try:
        news_full = conn.execute("SELECT COUNT(*) FROM dwd_news_full").fetchone()[0]
        tech_full = conn.execute("SELECT COUNT(*) FROM dwd_tech_full").fetchone()[0]
        wechat_cnt = conn.execute("SELECT COUNT(*) FROM dwd_wechat_articles").fetchone()[0]
        rep_cnt = conn.execute("SELECT COUNT(*) FROM dwd_research_reports").fetchone()[0]

        if my_assets and my_dq and ch_counts:
            c0 = ch_counts[0]
            return {
                "assets": int(my_assets[0]["cnt"]),
                "asset_price_rows": int(c0["asset_price_rows"]),
                "derived_sheets": int(c0["derived_sheets"]),
                "derived_rows": int(c0["derived_rows"]),
                "macro_calendar_rows": int(c0["macro_calendar_rows"]),
                "sentiment_daily_rows": int(c0["sentiment_daily_rows"]),
                "news_total_scanned": int(c0["news_total_scanned"]),
                "news_full_rows": int(news_full),
                "tech_total_scanned": int(c0["tech_total_scanned"]),
                "tech_full_rows": int(tech_full),
                "wechat_articles": int(wechat_cnt),
                "research_reports": int(rep_cnt),
                "dq_audit_files": int(my_dq[0]["files"]),
                "avg_completeness_pct": round(float(my_dq[0]["avg_comp"]), 2),
                "storage_engine": "MySQL_8.0+ClickHouse_24.8+MinIO_S3+FTS5",
            }

        return {
            "assets": conn.execute("SELECT COUNT(*) FROM dim_asset WHERE is_deleted = 0").fetchone()[0],
            "asset_price_rows": conn.execute("SELECT COUNT(*) FROM dwd_asset_price").fetchone()[0],
            "derived_sheets": conn.execute("SELECT COUNT(DISTINCT sheet_name) FROM dwd_derived_indicator").fetchone()[0],
            "derived_rows": conn.execute("SELECT COUNT(*) FROM dwd_derived_indicator").fetchone()[0],
            "macro_calendar_rows": conn.execute("SELECT COUNT(*) FROM dwd_macro_calendar").fetchone()[0],
            "sentiment_daily_rows": conn.execute("SELECT COUNT(*) FROM dws_sentiment_daily").fetchone()[0],
            "news_total_scanned": conn.execute("SELECT COALESCE(SUM(doc_count), 0) FROM dws_sentiment_daily WHERE source_type = 'news'").fetchone()[0],
            "news_full_rows": news_full,
            "tech_total_scanned": conn.execute("SELECT COALESCE(SUM(doc_count), 0) FROM dws_sentiment_daily WHERE source_type = 'tech_x'").fetchone()[0],
            "tech_full_rows": tech_full,
            "wechat_articles": wechat_cnt,
            "research_reports": rep_cnt,
            "dq_audit_files": conn.execute("SELECT COUNT(*) FROM dq_audit_report WHERE is_deleted = 0").fetchone()[0],
            "avg_completeness_pct": round(
                float(conn.execute("SELECT COALESCE(AVG(completeness_pct), 100.0) FROM dq_audit_report WHERE is_deleted = 0").fetchone()[0]),
                2,
            ),
        }
    finally:
        conn.close()


@app.get("/assets")
def list_assets(asset_class: Optional[str] = None) -> List[Dict[str, Any]]:
    if is_docker_mode():
        if asset_class:
            rows = mysql_query_all(
                "SELECT * FROM dim_asset WHERE is_deleted = 0 AND asset_class = %s ORDER BY asset_code",
                (asset_class,),
            )
        else:
            rows = mysql_query_all("SELECT * FROM dim_asset WHERE is_deleted = 0 ORDER BY asset_class, asset_code")
        if rows is not None:
            return rows

    conn = get_connection(DB_PATH)
    try:
        if asset_class:
            rows = conn.execute(
                "SELECT * FROM dim_asset WHERE is_deleted = 0 AND asset_class = ? ORDER BY asset_code",
                (asset_class,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM dim_asset WHERE is_deleted = 0 ORDER BY asset_class, asset_code"
            ).fetchall()
        return _rows_to_dicts(rows)
    finally:
        conn.close()


@app.get("/assets/{asset_code}/series")
def get_asset_series(
    asset_code: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = Query(default=1500, ge=10, le=15000),
) -> Dict[str, Any]:
    if is_docker_mode():
        my_meta = mysql_query_all("SELECT * FROM dim_asset WHERE asset_code = %s AND is_deleted = 0", (asset_code,))
        if my_meta is not None:
            if not my_meta:
                raise HTTPException(status_code=404, detail=f"未找到资产 {asset_code}")
            conds = ["asset_code = {code:String}"]
            params: Dict[str, Any] = {"code": asset_code, "lim": int(limit)}
            if start_date:
                conds.append("trade_date >= toDate({sd:String})")
                params["sd"] = start_date[:10]
            if end_date:
                conds.append("trade_date <= toDate({ed:String})")
                params["ed"] = end_date[:10]
            ch_rows = clickhouse_query_all(
                f"SELECT toString(trade_date) AS trade_date, value, daily_return "
                f"FROM dwd_asset_price FINAL WHERE {' AND '.join(conds)} "
                f"ORDER BY trade_date DESC LIMIT {{lim:UInt32}}",
                params,
            )
            if ch_rows is not None:
                return {"asset": my_meta[0], "series": list(reversed(ch_rows))}

    conn = get_connection(DB_PATH)
    try:
        meta = conn.execute("SELECT * FROM dim_asset WHERE asset_code = ? AND is_deleted = 0", (asset_code,)).fetchone()
        if not meta:
            raise HTTPException(status_code=404, detail=f"未找到资产 {asset_code}")
        clauses = ["asset_code = ?"]
        s_params: List[Any] = [asset_code]
        if start_date:
            clauses.append("trade_date >= ?")
            s_params.append(start_date)
        if end_date:
            clauses.append("trade_date <= ?")
            s_params.append(end_date)
        sql = (
            f"SELECT trade_date, value, daily_return FROM dwd_asset_price "
            f"WHERE {' AND '.join(clauses)} ORDER BY trade_date DESC LIMIT ?"
        )
        s_params.append(limit)
        rows = list(reversed(_rows_to_dicts(conn.execute(sql, s_params).fetchall())))
        return {"asset": dict(meta), "series": rows}
    finally:
        conn.close()


@app.get("/derived/sheets")
def list_derived_sheets() -> List[Dict[str, Any]]:
    if is_docker_mode():
        ch_rows = clickhouse_query_all(
            """
            SELECT sheet_name, series_name, unit, toInt64(count()) AS rows_count,
                   toString(min(trade_date)) AS start_date, toString(max(trade_date)) AS end_date
            FROM dwd_derived_indicator FINAL
            GROUP BY sheet_name, series_name, unit
            ORDER BY sheet_name, series_name
            """
        )
        if ch_rows is not None:
            return ch_rows

    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            """
            SELECT sheet_name, series_name, unit, COUNT(*) AS rows_count,
                   MIN(trade_date) AS start_date, MAX(trade_date) AS end_date
            FROM dwd_derived_indicator
            GROUP BY sheet_name, series_name, unit
            ORDER BY sheet_name, series_name
            """
        ).fetchall()
        return _rows_to_dicts(rows)
    finally:
        conn.close()


@app.get("/derived/series")
def get_derived_series(
    sheet_name: str,
    series_name: Optional[str] = None,
    limit: int = Query(default=1000, ge=10, le=10000),
) -> List[Dict[str, Any]]:
    if is_docker_mode():
        if series_name:
            ch_rows = clickhouse_query_all(
                "SELECT toString(trade_date) AS trade_date, sheet_name, series_name, value, unit "
                "FROM dwd_derived_indicator FINAL WHERE sheet_name = {sh:String} AND series_name = {sr:String} "
                "ORDER BY trade_date DESC LIMIT {lim:UInt32}",
                {"sh": sheet_name, "sr": series_name, "lim": int(limit)},
            )
        else:
            ch_rows = clickhouse_query_all(
                "SELECT toString(trade_date) AS trade_date, sheet_name, series_name, value, unit "
                "FROM dwd_derived_indicator FINAL WHERE sheet_name = {sh:String} "
                "ORDER BY trade_date DESC LIMIT {lim:UInt32}",
                {"sh": sheet_name, "lim": int(limit)},
            )
        if ch_rows is not None:
            return list(reversed(ch_rows))

    conn = get_connection(DB_PATH)
    try:
        if series_name:
            rows = conn.execute(
                "SELECT trade_date, sheet_name, series_name, value, unit FROM dwd_derived_indicator "
                "WHERE sheet_name = ? AND series_name = ? ORDER BY trade_date DESC LIMIT ?",
                (sheet_name, series_name, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT trade_date, sheet_name, series_name, value, unit FROM dwd_derived_indicator "
                "WHERE sheet_name = ? ORDER BY trade_date DESC LIMIT ?",
                (sheet_name, limit),
            ).fetchall()
        return list(reversed(_rows_to_dicts(rows)))
    finally:
        conn.close()


@app.get("/calendar")
def query_macro_calendar(
    keyword: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    major_only: bool = False,
    released_only: bool = False,
    surprise_only: bool = False,
) -> Dict[str, Any]:
    if is_docker_mode():
        conds = ["1=1"]
        params: Dict[str, Any] = {"lim": int(limit)}
        if keyword:
            conds.append("positionCaseInsensitiveUTF8(indicator_name, {kw:String}) > 0")
            params["kw"] = keyword
        if start_date:
            conds.append("occur_date >= toDate({sd:String})")
            params["sd"] = start_date[:10]
        if end_date:
            conds.append("occur_date <= toDate({ed:String})")
            params["ed"] = end_date[:10]
        if released_only:
            conds.append("isNotNull(fact_val)")
        if surprise_only:
            conds.append("isNotNull(surprise)")
        if major_only:
            conds.append("isNotNull(surprise) AND abs(surprise) > 0")
        w_sql = " AND ".join(conds)
        order_sql = "abs(coalesce(surprise, 0)) DESC, occur_date DESC" if major_only else "occur_date DESC, occur_time DESC"
        cnt_res = clickhouse_query_all(f"SELECT toInt64(count()) AS cnt FROM dwd_macro_calendar WHERE {w_sql}", params)
        ch_rows = clickhouse_query_all(
            f"SELECT toString(occur_date) AS occur_date, occur_time, country_code, indicator_name, "
            f"former_val, forecast_val, fact_val, surprise "
            f"FROM dwd_macro_calendar WHERE {w_sql} ORDER BY {order_sql} LIMIT {{lim:UInt32}}",
            params,
        )
        if cnt_res is not None and ch_rows is not None:
            return {"total": int(cnt_res[0]["cnt"]), "items": ch_rows}

    conn = get_connection(DB_PATH)
    try:
        clauses = ["1=1"]
        s_params: List[Any] = []
        if keyword:
            clauses.append("indicator_name LIKE ?")
            s_params.append(f"%{keyword}%")
        if start_date:
            clauses.append("occur_date >= ?")
            s_params.append(start_date)
        if end_date:
            clauses.append("occur_date <= ?")
            s_params.append(end_date)
        if released_only:
            clauses.append("fact_val IS NOT NULL")
        if surprise_only:
            clauses.append("surprise IS NOT NULL")
        if major_only:
            clauses.append("surprise IS NOT NULL AND ABS(surprise) > 0")
        where_sql = " AND ".join(clauses)
        order_sql = "ABS(COALESCE(surprise, 0)) DESC, occur_date DESC" if major_only else "occur_date DESC, occur_time DESC"
        total = conn.execute(f"SELECT COUNT(*) FROM dwd_macro_calendar WHERE {where_sql}", s_params).fetchone()[0]
        rows = conn.execute(
            f"SELECT occur_date, occur_time, country_code, indicator_name, former_val, forecast_val, fact_val, surprise "
            f"FROM dwd_macro_calendar WHERE {where_sql} ORDER BY {order_sql} LIMIT ?",
            s_params + [limit],
        ).fetchall()
        return {"total": total, "items": _rows_to_dicts(rows)}
    finally:
        conn.close()


@app.get("/sentiment/daily")
def get_sentiment_daily(source_type: Optional[str] = None, limit: int = Query(default=400, ge=10, le=3000)) -> List[Dict[str, Any]]:
    if is_docker_mode():
        if source_type:
            ch_rows = clickhouse_query_all(
                "SELECT toString(trade_date) AS trade_date, source_type, toInt64(doc_count) AS doc_count, "
                "avg_sentiment, pos_ratio, neg_ratio, engagement_score "
                "FROM dws_sentiment_daily FINAL WHERE source_type = {st:String} ORDER BY trade_date DESC LIMIT {lim:UInt32}",
                {"st": source_type, "lim": int(limit)},
            )
        else:
            ch_rows = clickhouse_query_all(
                "SELECT toString(trade_date) AS trade_date, source_type, toInt64(doc_count) AS doc_count, "
                "avg_sentiment, pos_ratio, neg_ratio, engagement_score "
                "FROM dws_sentiment_daily FINAL ORDER BY trade_date DESC LIMIT {lim:UInt32}",
                {"lim": int(limit)},
            )
        if ch_rows is not None:
            return list(reversed(ch_rows))

    conn = get_connection(DB_PATH)
    try:
        if source_type:
            rows = conn.execute(
                "SELECT * FROM dws_sentiment_daily WHERE source_type = ? ORDER BY trade_date DESC LIMIT ?",
                (source_type, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM dws_sentiment_daily ORDER BY trade_date DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return list(reversed(_rows_to_dicts(rows)))
    finally:
        conn.close()


@app.get("/sentiment/feed")
def get_sentiment_feed(
    source_type: str = Query(default="news", pattern="^(news|tech_x|wechat)$"),
    keyword: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> List[Dict[str, Any]]:
    return search_sentiment_corpus(source_type=source_type, keyword=keyword, page=1, page_size=limit)["items"]


_HIGH_SIGNAL_NEWS_COUNT_CACHE: Dict[str, int] = {}
_HIGH_SIGNAL_NEWS_FILTER_SQL = (
    "source = '财联社' AND title NOT LIKE '%融资余额%' AND title NOT LIKE '%融券%' "
    "AND title NOT LIKE '%大宗交易%' AND content NOT LIKE '%有投资者问%'"
)
_HIGH_SIGNAL_NEWS_FILTER_JOIN_SQL = (
    "n.source = '财联社' AND n.title NOT LIKE '%融资余额%' AND n.title NOT LIKE '%融券%' "
    "AND n.title NOT LIKE '%大宗交易%' AND n.content NOT LIKE '%有投资者问%'"
)


@app.get("/sentiment/search")
def search_sentiment_corpus(
    source_type: str = Query(default="news", pattern="^(news|tech_x|wechat)$"),
    keyword: Optional[str] = None,
    page: int = Query(default=1, ge=1, le=50000),
    page_size: int = Query(default=25, ge=1, le=200),
    high_signal_only: bool = Query(default=False),
) -> Dict[str, Any]:
    """Full-corpus paginated search across ALL 900k news, 41k tech X tweets, and 7.2k WeChat articles.

    Applies Gen-3 clause-level syntactic scoring live to the returned page so users
    see true syntactic polarity and signal tags instead of stale ingestion-time zeros.
    """
    from pipeline.sentiment_nlp import annotate_sentiment_doc

    conn = get_connection(DB_PATH)
    offset = (page - 1) * page_size
    try:
        if source_type == "news":
            table = "dwd_news_full" if conn.execute("SELECT COUNT(*) FROM dwd_news_full").fetchone()[0] > 0 else "dwd_news_sample"
            has_content = table == "dwd_news_full"
            sel_cols = "publish_date, title, content, source, stocks_json, sentiment_score" if has_content else "publish_date, title, '' AS content, source, stocks_json, sentiment_score"
            use_hs = high_signal_only and has_content
            if keyword:
                kw_clean = keyword.strip()
                use_fts = has_content and len(kw_clean) >= 2
                if use_fts:
                    try:
                        fts_q = '"' + kw_clean.replace('"', '""') + '"'
                        if len(kw_clean) >= 3:
                            extra_w = f" AND {_HIGH_SIGNAL_NEWS_FILTER_JOIN_SQL}" if use_hs else ""
                            if use_hs:
                                total = conn.execute(
                                    f"SELECT COUNT(*) FROM dwd_news_fts f JOIN dwd_news_full n ON n.id = f.rowid "
                                    f"WHERE dwd_news_fts MATCH ?{extra_w}",
                                    (fts_q,),
                                ).fetchone()[0]
                            else:
                                total = conn.execute(
                                    "SELECT COUNT(*) FROM dwd_news_fts WHERE dwd_news_fts MATCH ?",
                                    (fts_q,),
                                ).fetchone()[0]
                            rows = conn.execute(
                                f"SELECT n.publish_date, n.title, n.content, n.source, n.stocks_json, n.sentiment_score "
                                f"FROM dwd_news_fts f JOIN dwd_news_full n ON n.id = f.rowid "
                                f"WHERE dwd_news_fts MATCH ?{extra_w} ORDER BY n.publish_date DESC, n.id DESC LIMIT ? OFFSET ?",
                                (fts_q, page_size, offset),
                            ).fetchall()
                        else:
                            use_fts = False
                    except Exception:
                        use_fts = False
                if not use_fts:
                    like = f"%{kw_clean}%"
                    if has_content:
                        hs_and = f" AND {_HIGH_SIGNAL_NEWS_FILTER_SQL}" if use_hs else ""
                        total = conn.execute(
                            f"SELECT COUNT(*) FROM {table} WHERE (title LIKE ? OR content LIKE ?){hs_and}",
                            (like, like),
                        ).fetchone()[0]
                        rows = conn.execute(
                            f"SELECT {sel_cols} FROM {table} "
                            f"WHERE (title LIKE ? OR content LIKE ?){hs_and} ORDER BY publish_date DESC, id DESC LIMIT ? OFFSET ?",
                            (like, like, page_size, offset),
                        ).fetchall()
                    else:
                        total = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE title LIKE ?", (like,)).fetchone()[0]
                        rows = conn.execute(
                            f"SELECT {sel_cols} FROM {table} "
                            "WHERE title LIKE ? ORDER BY publish_date DESC, id DESC LIMIT ? OFFSET ?",
                            (like, page_size, offset),
                        ).fetchall()
            else:
                if use_hs:
                    cache_k = str(DB_PATH)
                    total = _HIGH_SIGNAL_NEWS_COUNT_CACHE.get(cache_k)
                    if total is None:
                        total = int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {_HIGH_SIGNAL_NEWS_FILTER_SQL}").fetchone()[0])
                        _HIGH_SIGNAL_NEWS_COUNT_CACHE[cache_k] = total
                    rows = conn.execute(
                        f"SELECT {sel_cols} FROM {table} WHERE {_HIGH_SIGNAL_NEWS_FILTER_SQL} "
                        "ORDER BY publish_date DESC, id DESC LIMIT ? OFFSET ?",
                        (page_size, offset),
                    ).fetchall()
                else:
                    total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    rows = conn.execute(
                        f"SELECT {sel_cols} FROM {table} "
                        "ORDER BY publish_date DESC, id DESC LIMIT ? OFFSET ?",
                        (page_size, offset),
                    ).fetchall()
        elif source_type == "tech_x":
            table = "dwd_tech_full" if conn.execute("SELECT COUNT(*) FROM dwd_tech_full").fetchone()[0] > 0 else "dwd_tech_sample"
            if keyword:
                like = f"%{keyword}%"
                total = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE text LIKE ? OR author LIKE ?", (like, like)).fetchone()[0]
                rows = conn.execute(
                    f"SELECT publish_date, author, text, like_count, retweet_count, view_count, sentiment_score "
                    f"FROM {table} WHERE text LIKE ? OR author LIKE ? ORDER BY view_count DESC LIMIT ? OFFSET ?",
                    (like, like, page_size, offset),
                ).fetchall()
            else:
                total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                rows = conn.execute(
                    f"SELECT publish_date, author, text, like_count, retweet_count, view_count, sentiment_score "
                    f"FROM {table} ORDER BY view_count DESC LIMIT ? OFFSET ?",
                    (page_size, offset),
                ).fetchall()
        else:
            if keyword:
                like = f"%{keyword}%"
                total = conn.execute("SELECT COUNT(*) FROM dwd_wechat_articles WHERE title LIKE ?", (like,)).fetchone()[0]
                rows = conn.execute(
                    "SELECT publish_date, title, account_name, url, sentiment_score FROM dwd_wechat_articles "
                    "WHERE title LIKE ? ORDER BY publish_date DESC LIMIT ? OFFSET ?",
                    (like, page_size, offset),
                ).fetchall()
            else:
                total = conn.execute("SELECT COUNT(*) FROM dwd_wechat_articles").fetchone()[0]
                rows = conn.execute(
                    "SELECT publish_date, title, account_name, url, sentiment_score FROM dwd_wechat_articles "
                    "ORDER BY publish_date DESC LIMIT ? OFFSET ?",
                    (page_size, offset),
                ).fetchall()

        items = _rows_to_dicts(rows)
        lang = "en" if source_type == "tech_x" else "zh"
        for it in items:
            ann = annotate_sentiment_doc(
                title=str(it.get("title") or it.get("text") or ""),
                content=str(it.get("content") or ""),
                lang=lang,
            )
            it["sentiment_score"] = ann["sentiment_score"]
            it["sentiment_label"] = ann["sentiment_label"]
            it["signal_tags"] = ann["signal_tags"]

        return {
            "source_type": source_type,
            "keyword": keyword or "",
            "high_signal_only": bool(high_signal_only),
            "page": page,
            "page_size": page_size,
            "total": int(total),
            "items": items,
        }
    finally:
        conn.close()


class SentimentAnalyzeRequest(BaseModel):
    texts: Optional[List[str]] = None
    documents: Optional[List[Dict[str, Any]]] = None
    lang: str = "zh"
    top_k_evidence: int = 4


@app.get("/sentiment/narrative-summary")
def get_sentiment_narrative_summary(
    keyword: Optional[str] = None,
    source_type: str = Query(default="all", pattern="^(all|news|wechat|reports|tech_x)$"),
    limit: int = Query(default=120, ge=10, le=500),
) -> Dict[str, Any]:
    """Multi-source syntactic sentiment & extractive MMR narrative digest across News, WeChat, Reports & X."""
    from pipeline.sentiment_nlp import summarize_financial_narratives

    conn = get_connection(DB_PATH)
    docs: List[Dict[str, Any]] = []
    kw = (keyword or "").strip()
    like = f"%{kw}%"

    try:
        if source_type in ("all", "news"):
            n_lim = limit if source_type == "news" else max(40, int(limit * 0.55))
            has_full = conn.execute("SELECT COUNT(*) FROM dwd_news_full").fetchone()[0] > 0
            tbl = "dwd_news_full" if has_full else "dwd_news_sample"
            c_expr = "substr(content, 1, 320)" if has_full else "''"
            if kw:
                w_sql = "WHERE (title LIKE ? OR content LIKE ?)" if has_full else "WHERE title LIKE ?"
                p_args = [like, like, n_lim] if has_full else [like, n_lim]
                rows = conn.execute(
                    f"SELECT publish_date, source, title, {c_expr} AS body FROM {tbl} {w_sql} ORDER BY publish_date DESC LIMIT ?",
                    p_args,
                ).fetchall()
            else:
                src_clause = "WHERE source = '财联社'" if has_full else ""
                rows = conn.execute(
                    f"SELECT publish_date, source, title, {c_expr} AS body FROM {tbl} {src_clause} ORDER BY publish_date DESC LIMIT ?",
                    (n_lim,),
                ).fetchall()
            for r in rows:
                docs.append({"date": r["publish_date"], "source": r["source"] or "财联社", "title": r["title"], "content": r["body"], "lang": "zh"})

        if source_type in ("all", "wechat"):
            w_lim = limit if source_type == "wechat" else max(20, int(limit * 0.25))
            if kw:
                rows = conn.execute(
                    "SELECT publish_date, account_name, title FROM dwd_wechat_articles WHERE title LIKE ? ORDER BY publish_date DESC LIMIT ?",
                    (like, w_lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT publish_date, account_name, title FROM dwd_wechat_articles ORDER BY publish_date DESC LIMIT ?",
                    (w_lim,),
                ).fetchall()
            for r in rows:
                docs.append({"date": r["publish_date"], "source": f"首席宏观·{r['account_name']}", "title": r["title"], "content": "", "lang": "zh"})

        if source_type in ("all", "reports"):
            r_lim = limit if source_type == "reports" else max(15, int(limit * 0.20))
            if kw:
                rows = conn.execute(
                    "SELECT report_date, institution, title, object_key, summary_preview FROM dwd_research_reports "
                    "WHERE title LIKE ? OR summary_preview LIKE ? ORDER BY report_date DESC LIMIT ?",
                    (like, like, r_lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT report_date, institution, title, object_key, summary_preview FROM dwd_research_reports ORDER BY report_date DESC LIMIT ?",
                    (r_lim,),
                ).fetchall()
            contents = read_report_objects([r["object_key"] for r in rows], MINIO_MIRROR_DIR)
            for r in rows:
                body = contents.get(r["object_key"]) or r["summary_preview"] or ""
                docs.append({"date": r["report_date"], "source": f"机构研报·{r['institution']}", "title": r["title"], "content": body[:500], "lang": "zh"})

        if source_type == "tech_x":
            has_tf = conn.execute("SELECT COUNT(*) FROM dwd_tech_full").fetchone()[0] > 0
            ttbl = "dwd_tech_full" if has_tf else "dwd_tech_sample"
            if kw:
                rows = conn.execute(
                    f"SELECT publish_date, author, text FROM {ttbl} WHERE text LIKE ? OR author LIKE ? ORDER BY view_count DESC LIMIT ?",
                    (like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT publish_date, author, text FROM {ttbl} ORDER BY publish_date DESC, view_count DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            for r in rows:
                docs.append({"date": r["publish_date"], "source": f"X·{r['author']}", "title": str(r["text"] or "")[:110], "content": r["text"], "lang": "en"})
    finally:
        conn.close()

    digest = summarize_financial_narratives(docs, top_k_evidence=4)
    digest["query"] = {"source_type": source_type, "keyword": kw, "requested_limit": limit}
    return digest


@app.post("/sentiment/analyze")
def analyze_custom_texts(req: SentimentAnalyzeRequest) -> Dict[str, Any]:
    """Run clause-level syntactic scoring + MMR narrative summarization on user-supplied texts or document objects."""
    from pipeline.sentiment_nlp import score_clause_syntactic_en, score_clause_syntactic_zh, summarize_financial_narratives

    raw_docs: List[Dict[str, Any]] = []
    if req.documents:
        raw_docs.extend(req.documents[:300])
    if req.texts:
        for t in req.texts[:300]:
            raw_docs.append({"title": str(t)[:120], "content": str(t), "lang": req.lang})

    per_doc: List[Dict[str, Any]] = []
    for idx_d, d in enumerate(raw_docs):
        txt = f"{d.get('title', '')} {d.get('content', '')}".strip()
        lg = str(d.get("lang") or req.lang)
        if lg == "en":
            pol, pan = score_clause_syntactic_en(txt)
            per_doc.append({"index": idx_d, "polarity_score": pol, "panic_hits": pan, "policy_net": 0.0, "corp_breadth": 0.0, "epistemic_uncertainty": 0.0})
        else:
            pol, pan, pnet, corp, unc = score_clause_syntactic_zh(txt)
            per_doc.append({"index": idx_d, "polarity_score": pol, "panic_hits": pan, "policy_net": pnet, "corp_breadth": corp, "epistemic_uncertainty": unc})

    return {
        "count": len(per_doc),
        "items": per_doc,
        "narrative_summary": summarize_financial_narratives(raw_docs, top_k_evidence=max(1, min(req.top_k_evidence, 8))),
    }


@app.get("/reports")
def list_reports(
    keyword: Optional[str] = None,
    institution: Optional[str] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    page: Annotated[int, Query(ge=1, le=50000)] = 1,
    page_size: Annotated[Optional[int], Query(ge=1, le=200)] = None,
) -> Dict[str, Any]:
    from collections import Counter
    size = page_size if page_size is not None else limit
    conn = get_connection(DB_PATH)
    try:
        clauses = ["1=1"]
        params: List[Any] = []
        if keyword:
            clauses.append("(title LIKE ? OR summary_preview LIKE ? OR topics_json LIKE ?)")
            params.extend([f"%{keyword}%"] * 3)
        if institution:
            clauses.append("institution = ?")
            params.append(institution)
        where_sql = " AND ".join(clauses)
        topics = Counter()
        total = 0
        for (encoded,) in conn.execute(f"SELECT topics_json FROM dwd_research_reports WHERE {where_sql}", params):
            total += 1
            topics.update(set(json.loads(encoded or "[]")))
        rows = conn.execute(
            f"SELECT id, report_date, institution, title, topics_json, sentiment_score, char_count, summary_preview "
            f"FROM dwd_research_reports WHERE {where_sql} ORDER BY report_date DESC, id DESC LIMIT ? OFFSET ?",
            params + [size, (page-1)*size],
        ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["topics"] = json.loads(d.pop("topics_json") or "[]")
            items.append(d)
        return {"total": total, "items": items, "page": page, "page_size": size,
                "topic_counts": dict(sorted(topics.items()))}
    finally:
        conn.close()


@app.get("/reports/{report_id}")
def get_report_detail(report_id: int) -> Dict[str, Any]:
    conn = get_connection(DB_PATH)
    try:
        row = conn.execute("SELECT * FROM dwd_research_reports WHERE id = ?", (report_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="研报不存在")
        d = dict(row)
        d["topics"] = json.loads(d.pop("topics_json") or "[]")
        content = read_report_object(d["object_key"], MINIO_MIRROR_DIR)
        d["full_text_available"] = bool(content)
        d["content_markdown"] = content or ""
        return d
    finally:
        conn.close()


@app.get("/quality")
def get_data_quality() -> Dict[str, Any]:
    raw_items = None
    if is_docker_mode():
        raw_items = mysql_query_all(
            "SELECT * FROM dq_audit_report WHERE is_deleted = 0 ORDER BY dataset_category, source_file"
        )

    conn = get_connection(DB_PATH)
    try:
        if raw_items is None:
            raw_items = _rows_to_dicts(
                conn.execute(
                    "SELECT * FROM dq_audit_report WHERE is_deleted = 0 ORDER BY dataset_category, source_file"
                ).fetchall()
            )
        # A scheduled release can be in the future and has no observation yet.
        calendar_last, schedule_end, observed, scheduled = conn.execute(
            "SELECT MAX(CASE WHEN fact_val IS NOT NULL THEN occur_date END), "
            "MAX(occur_date), COUNT(fact_val), COUNT(*) FROM dwd_macro_calendar"
        ).fetchone()
        latest_dates = {
            "price": (conn.execute("SELECT MAX(trade_date) FROM dwd_asset_price").fetchone()[0], "2026-04-30"),
            "derived": (conn.execute("SELECT MAX(trade_date) FROM dwd_derived_indicator").fetchone()[0], "2026-10-09"),
            "calendar": (calendar_last, "2026-04-30"),
            "news": (conn.execute("SELECT MAX(trade_date) FROM dws_sentiment_daily WHERE source_type IN ('news','tech_x','wechat')").fetchone()[0], "2026-10-13"),
            "report": (conn.execute("SELECT MAX(report_date) FROM dwd_research_reports").fetchone()[0], "2026-10-06"),
        }
    finally:
        conn.close()

    items = []
    for d in raw_items:
        row = dict(d)
        rs = row.get("repair_suggestion")
        if isinstance(rs, str):
            row["repair_suggestion"] = json.loads(rs or "[]")
        elif rs is None:
            row["repair_suggestion"] = []
        row["completeness_pct"] = float(row["completeness_pct"])
        items.append(row)

    tolerance_days = 5
    timeliness_by_category = []
    on_time_cnt = 0
    for cat, (max_dt, target_dt) in latest_dates.items():
        try:
            d_max = date.fromisoformat(str(max_dt)[:10])
            d_tgt = date.fromisoformat(target_dt)
            lag_days = max(0, (d_tgt - d_max).days)
        except ValueError:
            lag_days = None
        ok = lag_days is not None and lag_days <= tolerance_days
        if ok:
            on_time_cnt += 1
        timeliness_by_category.append(
            {
                "dataset_category": cat,
                "latest_date": str(max_dt)[:10] if max_dt else None,
                "target_cutoff_date": target_dt,
                "lag_days": lag_days,
                "timeliness_status": "ON_TIME" if ok else ("MISSING" if lag_days is None else "DELAYED"),
                **({"scheduled_through": schedule_end, "observed_rows": observed,
                    "rows_without_value": scheduled - observed} if cat == "calendar" else {}),
            }
        )

    paths = {physical_source(x["source_file"]) for x in items if x.get("source_file")}
    total_in = sum(int(x["input_rows"]) for x in items)
    total_ok = sum(int(x["accepted_rows"]) for x in items)
    reference_rows = sum(int(x["accepted_rows"]) for x in items
                         if str(x["source_file"]).replace("\\", "/").split("/")[-1] == "代码对照.csv")
    total_bad = sum(int(x["quarantined_rows"]) for x in items)
    total_dup = sum(int(x["duplicate_rows"]) for x in items)
    comp_pct = round(100.0 * total_ok / max(total_in, 1), 4)
    if total_bad > 0 and comp_pct >= 100.0:
        comp_pct = 99.9999
    consistency_pct = round(100.0 * (total_in - total_bad - total_dup) / max(total_in, 1), 4)
    timeliness_pct = round(100.0 * on_time_cnt / max(len(timeliness_by_category), 1), 2)

    return {
        "summary": {
            # Older clients expect this alias to count audit records, including Excel sheets.
            "files_audited": len(items),
            "audit_items": len(items),
            "physical_files": len(paths),
            "total_input_rows": total_in,
            "total_accepted_rows": total_ok,
            "accepted_business_rows": total_ok - reference_rows,
            "accepted_reference_rows": reference_rows,
            "total_quarantined_rows": total_bad,
            "total_duplicate_rows": total_dup,
            "overall_completeness_pct": comp_pct,
            "overall_consistency_pct": consistency_pct,
            "overall_timeliness_pct": timeliness_pct,
            "on_time_categories": on_time_cnt,
            "category_count": len(timeliness_by_category),
            "timeliness_tolerance_days": tolerance_days,
            "timeliness_by_category": timeliness_by_category,
            "denominator_note": f"有效入库 {total_ok:,} / 原始输入 {total_in:,}（业务 {total_ok-reference_rows:,} 行，代码对照 {reference_rows:,} 行，隔离 {total_bad:,} 行）",
        },
        "items": items,
    }


@app.get("/quality/quarantine")
def get_quarantine_samples(
    source_file: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    role: str = Depends(resolve_data_role),
) -> List[Dict[str, Any]]:
    conn = get_connection(DB_PATH)
    try:
        if source_file:
            rows = conn.execute(
                "SELECT * FROM dq_quarantine_sample WHERE source_file = ? ORDER BY id DESC LIMIT ?",
                (source_file, limit),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM dq_quarantine_sample ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = _rows_to_dicts(rows)
        if role not in ("analyst", "admin"):
            for item in out:
                raw_v = str(item.get("raw_value", ""))
                item["raw_value"] = (raw_v[:3] + "*** [需登录 Analyst/Admin 查看原值]") if raw_v else "*** [受限]"
                item["masked_by_rbac"] = True
        else:
            for item in out:
                item["masked_by_rbac"] = False
        return out
    finally:
        conn.close()


def _current_lineage(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Serve the current pipeline definition when the stored graph predates the fusion signals."""
    routes = {(r.get("source_node"), r.get("target_node")) for r in rows}
    if all((source, target) in routes for source, _, target, _, _ in LINEAGE_EDGES):
        return rows
    keys = ("source_node", "source_layer", "target_node", "target_layer", "transform_desc")
    return [{"id": i, **dict(zip(keys, edge))} for i, edge in enumerate(LINEAGE_EDGES, 1)]


@app.get("/lineage")
def get_data_lineage() -> List[Dict[str, Any]]:
    if is_docker_mode():
        rows = mysql_query_all("SELECT * FROM data_lineage WHERE is_deleted = 0 ORDER BY id")
        if rows is not None:
            return _current_lineage(rows)

    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute("SELECT * FROM data_lineage WHERE is_deleted = 0 ORDER BY id").fetchall()
        return _current_lineage(_rows_to_dicts(rows))
    finally:
        conn.close()


class CleanPreviewRequest(BaseModel):
    code: str
    kind: str = "价格"
    unit: str = "指数点"
    rows: List[Dict[str, Any]]
    date_col: str = "date"
    value_col: str = "close"


@app.post("/clean/preview")
def preview_clean(req: CleanPreviewRequest) -> Dict[str, Any]:
    try:
        import numpy as np

        df = pd.DataFrame(req.rows)
        good, bad, copies, gaps = clean_series(df, req.date_col, req.value_col, req.code, req.kind, req.unit)

        def _json_safe(frame: pd.DataFrame) -> List[Dict[str, Any]]:
            sub = frame.head(20).replace([np.inf, -np.inf], np.nan).astype(object)
            sub = sub.where(pd.notna(sub), None)
            return sub.to_dict("records")

        return {
            "accepted": len(good),
            "quarantined": len(bad),
            "duplicates": len(copies),
            "missing_gaps": len(gaps),
            "sample_clean": _json_safe(good),
            "sample_quarantine": _json_safe(bad),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
