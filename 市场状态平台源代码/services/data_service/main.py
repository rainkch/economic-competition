"""Data Microservice (port 8001): Unified 5-Source Data Query (MySQL/ClickHouse/MinIO/FTS5), Quality (Completeness/Consistency/Timeliness), Lineage & Data Permissions."""
from __future__ import annotations

from datetime import date
import json
from typing import Any, Dict, List, Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from pipeline.cleaner_core import clean_series
from pipeline.database import DB_PATH, MINIO_MIRROR_DIR, get_connection
from services.common.storage_adapters import (
    clickhouse_query_all,
    is_docker_mode,
    mysql_query_all,
    read_report_object,
)

app = FastAPI(title="Market Regime Data Service", version="1.2.0")


def _rows_to_dicts(rows) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "data-service", "docker_distributed": is_docker_mode()}


@app.get("/overview")
def dataset_overview() -> Dict[str, Any]:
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
        if major_only:
            conds.append("isNotNull(surprise) AND abs(surprise) > 0")
        w_sql = " AND ".join(conds)
        order_sql = "abs(coalesce(surprise, 0)) DESC, occur_date DESC" if major_only else "occur_date DESC"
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
        if major_only:
            clauses.append("surprise IS NOT NULL AND ABS(surprise) > 0")
        where_sql = " AND ".join(clauses)
        order_sql = "ABS(COALESCE(surprise, 0)) DESC, occur_date DESC" if major_only else "occur_date DESC"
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


@app.get("/sentiment/search")
def search_sentiment_corpus(
    source_type: str = Query(default="news", pattern="^(news|tech_x|wechat)$"),
    keyword: Optional[str] = None,
    page: int = Query(default=1, ge=1, le=50000),
    page_size: int = Query(default=25, ge=1, le=200),
) -> Dict[str, Any]:
    """Full-corpus paginated search across ALL 900k news, 41k tech X tweets, and 7.2k WeChat articles."""
    conn = get_connection(DB_PATH)
    offset = (page - 1) * page_size
    try:
        if source_type == "news":
            table = "dwd_news_full" if conn.execute("SELECT COUNT(*) FROM dwd_news_full").fetchone()[0] > 0 else "dwd_news_sample"
            has_content = table == "dwd_news_full"
            sel_cols = "publish_date, title, content, source, stocks_json, sentiment_score" if has_content else "publish_date, title, '' AS content, source, stocks_json, sentiment_score"
            if keyword:
                kw_clean = keyword.strip()
                use_fts = has_content and len(kw_clean) >= 2
                if use_fts:
                    try:
                        fts_q = '"' + kw_clean.replace('"', '""') + '"'
                        if len(kw_clean) >= 3:
                            total = conn.execute(
                                "SELECT COUNT(*) FROM dwd_news_fts WHERE dwd_news_fts MATCH ?",
                                (fts_q,),
                            ).fetchone()[0]
                            rows = conn.execute(
                                "SELECT n.publish_date, n.title, n.content, n.source, n.stocks_json, n.sentiment_score "
                                "FROM dwd_news_fts f JOIN dwd_news_full n ON n.id = f.rowid "
                                "WHERE dwd_news_fts MATCH ? ORDER BY n.publish_date DESC, n.id DESC LIMIT ? OFFSET ?",
                                (fts_q, page_size, offset),
                            ).fetchall()
                        else:
                            use_fts = False
                    except Exception:
                        use_fts = False
                if not use_fts:
                    like = f"%{kw_clean}%"
                    if has_content:
                        total = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE title LIKE ? OR content LIKE ?", (like, like)).fetchone()[0]
                        rows = conn.execute(
                            f"SELECT {sel_cols} FROM {table} "
                            "WHERE title LIKE ? OR content LIKE ? ORDER BY publish_date DESC, id DESC LIMIT ? OFFSET ?",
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
        return {
            "source_type": source_type,
            "keyword": keyword or "",
            "page": page,
            "page_size": page_size,
            "total": int(total),
            "items": _rows_to_dicts(rows),
        }
    finally:
        conn.close()


@app.get("/reports")
def list_reports(
    keyword: Optional[str] = None,
    institution: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> Dict[str, Any]:
    conn = get_connection(DB_PATH)
    try:
        clauses = ["1=1"]
        params: List[Any] = []
        if keyword:
            clauses.append("(title LIKE ? OR summary_preview LIKE ?)")
            params.extend([f"%{keyword}%", f"%{keyword}%"])
        if institution:
            clauses.append("institution = ?")
            params.append(institution)
        where_sql = " AND ".join(clauses)
        total = conn.execute(f"SELECT COUNT(*) FROM dwd_research_reports WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT id, report_date, institution, title, topics_json, sentiment_score, char_count, summary_preview "
            f"FROM dwd_research_reports WHERE {where_sql} ORDER BY report_date DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["topics"] = json.loads(d.pop("topics_json") or "[]")
            items.append(d)
        return {"total": total, "items": items}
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
        d["content_markdown"] = content if content is not None else d["summary_preview"]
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
        # Compute per-category Timeliness (latest ingested business date vs dataset official cutoff)
        latest_dates = {
            "price": (conn.execute("SELECT MAX(trade_date) FROM dwd_asset_price").fetchone()[0] or "2026-04-30", "2026-04-30"),
            "derived": (conn.execute("SELECT MAX(trade_date) FROM dwd_derived_indicator").fetchone()[0] or "2026-10-09", "2026-10-09"),
            "calendar": (conn.execute("SELECT MAX(occur_date) FROM dwd_macro_calendar").fetchone()[0] or "2026-04-30", "2026-04-30"),
            "news": (conn.execute("SELECT MAX(trade_date) FROM dws_sentiment_daily WHERE source_type IN ('news','tech_x','wechat')").fetchone()[0] or "2026-10-13", "2026-10-13"),
            "report": (conn.execute("SELECT MAX(report_date) FROM dwd_research_reports").fetchone()[0] or "2026-10-06", "2026-10-06"),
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

    timeliness_by_category = []
    on_time_cnt = 0
    for cat, (max_dt, target_dt) in latest_dates.items():
        try:
            d_max = date.fromisoformat(str(max_dt)[:10])
            d_tgt = date.fromisoformat(target_dt)
            lag_days = max(0, (d_tgt - d_max).days)
        except ValueError:
            lag_days = 0
        ok = lag_days <= 5
        if ok:
            on_time_cnt += 1
        timeliness_by_category.append(
            {
                "dataset_category": cat,
                "latest_date": str(max_dt)[:10],
                "target_cutoff_date": target_dt,
                "lag_days": lag_days,
                "timeliness_status": "ON_TIME" if ok else "DELAYED",
            }
        )

    total_in = sum(int(x["input_rows"]) for x in items)
    total_ok = sum(int(x["accepted_rows"]) for x in items)
    total_bad = sum(int(x["quarantined_rows"]) for x in items)
    total_dup = sum(int(x["duplicate_rows"]) for x in items)
    comp_pct = round(100.0 * total_ok / max(total_in, 1), 4)
    if total_bad > 0 and comp_pct >= 100.0:
        comp_pct = 99.9999
    consistency_pct = round(100.0 * (total_in - total_bad - total_dup) / max(total_in, 1), 4)
    timeliness_pct = round(100.0 * on_time_cnt / max(len(timeliness_by_category), 1), 2)

    return {
        "summary": {
            "files_audited": len(items),
            "total_input_rows": total_in,
            "total_accepted_rows": total_ok,
            "total_quarantined_rows": total_bad,
            "total_duplicate_rows": total_dup,
            "overall_completeness_pct": comp_pct,
            "overall_consistency_pct": consistency_pct,
            "overall_timeliness_pct": timeliness_pct,
            "timeliness_by_category": timeliness_by_category,
            "denominator_note": f"有效入库 {total_ok:,} / 原始输入 {total_in:,}（隔离 {total_bad:,} 行）",
        },
        "items": items,
    }


@app.get("/quality/quarantine")
def get_quarantine_samples(
    source_file: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    role: str = Query(default="viewer"),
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


@app.get("/lineage")
def get_data_lineage() -> List[Dict[str, Any]]:
    if is_docker_mode():
        rows = mysql_query_all("SELECT * FROM data_lineage WHERE is_deleted = 0 ORDER BY id")
        if rows is not None:
            return rows

    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute("SELECT * FROM data_lineage WHERE is_deleted = 0 ORDER BY id").fetchall()
        return _rows_to_dicts(rows)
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
