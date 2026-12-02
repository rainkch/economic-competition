"""Data Microservice (port 8001): Unified 5-Source Data Query, Quality Audit, Lineage & Online Cleaner."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from pipeline.cleaner_core import clean_series
from pipeline.database import DB_PATH, MINIO_MIRROR_DIR, get_connection

app = FastAPI(title="Market Regime Data Service", version="1.0.0")


def _rows_to_dicts(rows) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "data-service"}


@app.get("/overview")
def dataset_overview() -> Dict[str, Any]:
    conn = get_connection(DB_PATH)
    try:
        counts = {
            "assets": conn.execute("SELECT COUNT(*) FROM dim_asset WHERE is_deleted = 0").fetchone()[0],
            "asset_price_rows": conn.execute("SELECT COUNT(*) FROM dwd_asset_price").fetchone()[0],
            "derived_sheets": conn.execute("SELECT COUNT(DISTINCT sheet_name) FROM dwd_derived_indicator").fetchone()[0],
            "derived_rows": conn.execute("SELECT COUNT(*) FROM dwd_derived_indicator").fetchone()[0],
            "macro_calendar_rows": conn.execute("SELECT COUNT(*) FROM dwd_macro_calendar").fetchone()[0],
            "sentiment_daily_rows": conn.execute("SELECT COUNT(*) FROM dws_sentiment_daily").fetchone()[0],
            "news_total_scanned": conn.execute("SELECT COALESCE(SUM(doc_count), 0) FROM dws_sentiment_daily WHERE source_type = 'news'").fetchone()[0],
            "news_full_rows": conn.execute("SELECT COUNT(*) FROM dwd_news_full").fetchone()[0],
            "tech_total_scanned": conn.execute("SELECT COALESCE(SUM(doc_count), 0) FROM dws_sentiment_daily WHERE source_type = 'tech_x'").fetchone()[0],
            "tech_full_rows": conn.execute("SELECT COUNT(*) FROM dwd_tech_full").fetchone()[0],
            "wechat_articles": conn.execute("SELECT COUNT(*) FROM dwd_wechat_articles").fetchone()[0],
            "research_reports": conn.execute("SELECT COUNT(*) FROM dwd_research_reports").fetchone()[0],
            "dq_audit_files": conn.execute("SELECT COUNT(*) FROM dq_audit_report WHERE is_deleted = 0").fetchone()[0],
            "avg_completeness_pct": round(
                float(conn.execute("SELECT COALESCE(AVG(completeness_pct), 100.0) FROM dq_audit_report WHERE is_deleted = 0").fetchone()[0]),
                2,
            ),
        }
        return counts
    finally:
        conn.close()


@app.get("/assets")
def list_assets(asset_class: Optional[str] = None) -> List[Dict[str, Any]]:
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
    conn = get_connection(DB_PATH)
    try:
        meta = conn.execute("SELECT * FROM dim_asset WHERE asset_code = ? AND is_deleted = 0", (asset_code,)).fetchone()
        if not meta:
            raise HTTPException(status_code=404, detail=f"未找到资产 {asset_code}")
        clauses = ["asset_code = ?"]
        params: List[Any] = [asset_code]
        if start_date:
            clauses.append("trade_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("trade_date <= ?")
            params.append(end_date)
        sql = (
            f"SELECT trade_date, value, daily_return FROM dwd_asset_price "
            f"WHERE {' AND '.join(clauses)} ORDER BY trade_date DESC LIMIT ?"
        )
        params.append(limit)
        rows = list(reversed(_rows_to_dicts(conn.execute(sql, params).fetchall())))
        return {"asset": dict(meta), "series": rows}
    finally:
        conn.close()


@app.get("/derived/sheets")
def list_derived_sheets() -> List[Dict[str, Any]]:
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
) -> Dict[str, Any]:
    conn = get_connection(DB_PATH)
    try:
        clauses = ["1=1"]
        params: List[Any] = []
        if keyword:
            clauses.append("indicator_name LIKE ?")
            params.append(f"%{keyword}%")
        if start_date:
            clauses.append("occur_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("occur_date <= ?")
            params.append(end_date)
        where_sql = " AND ".join(clauses)
        total = conn.execute(f"SELECT COUNT(*) FROM dwd_macro_calendar WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT occur_date, occur_time, country_code, indicator_name, former_val, forecast_val, fact_val, surprise "
            f"FROM dwd_macro_calendar WHERE {where_sql} ORDER BY occur_date DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        return {"total": total, "items": _rows_to_dicts(rows)}
    finally:
        conn.close()


@app.get("/sentiment/daily")
def get_sentiment_daily(source_type: Optional[str] = None, limit: int = Query(default=400, ge=10, le=3000)) -> List[Dict[str, Any]]:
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
                use_fts = has_content and len(kw_clean) >= 3
                if use_fts:
                    try:
                        fts_q = '"' + kw_clean.replace('"', '""') + '"'
                        total = conn.execute(
                            "SELECT COUNT(*) FROM dwd_news_fts WHERE dwd_news_fts MATCH ?",
                            (fts_q,),
                        ).fetchone()[0]
                        rows = conn.execute(
                            f"SELECT n.publish_date, n.title, n.content, n.source, n.stocks_json, n.sentiment_score "
                            "FROM dwd_news_fts f JOIN dwd_news_full n ON n.id = f.rowid "
                            "WHERE dwd_news_fts MATCH ? ORDER BY n.publish_date DESC, n.id DESC LIMIT ? OFFSET ?",
                            (fts_q, page_size, offset),
                        ).fetchall()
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
        from services.common.storage_adapters import read_report_object

        content = read_report_object(d["object_key"], MINIO_MIRROR_DIR)
        d["content_markdown"] = content if content is not None else d["summary_preview"]
        return d
    finally:
        conn.close()


@app.get("/quality")
def get_data_quality() -> Dict[str, Any]:
    conn = get_connection(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT * FROM dq_audit_report WHERE is_deleted = 0 ORDER BY dataset_category, source_file"
        ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["repair_suggestion"] = json.loads(d["repair_suggestion"] or "[]")
            items.append(d)
        total_in = sum(x["input_rows"] for x in items)
        total_ok = sum(x["accepted_rows"] for x in items)
        total_bad = sum(x["quarantined_rows"] for x in items)
        comp_pct = round(100.0 * total_ok / max(total_in, 1), 4)
        if total_bad > 0 and comp_pct >= 100.0:
            comp_pct = 99.9999
        return {
            "summary": {
                "files_audited": len(items),
                "total_input_rows": total_in,
                "total_accepted_rows": total_ok,
                "total_quarantined_rows": total_bad,
                "overall_completeness_pct": comp_pct,
                "denominator_note": f"有效入库 {total_ok:,} / 原始输入 {total_in:,}（隔离 {total_bad:,} 行）",
            },
            "items": items,
        }
    finally:
        conn.close()


@app.get("/quality/quarantine")
def get_quarantine_samples(source_file: Optional[str] = None, limit: int = Query(default=100, ge=1, le=500)) -> List[Dict[str, Any]]:
    conn = get_connection(DB_PATH)
    try:
        if source_file:
            rows = conn.execute(
                "SELECT * FROM dq_quarantine_sample WHERE source_file = ? ORDER BY id DESC LIMIT ?",
                (source_file, limit),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM dq_quarantine_sample ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return _rows_to_dicts(rows)
    finally:
        conn.close()


@app.get("/lineage")
def get_data_lineage() -> List[Dict[str, Any]]:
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
