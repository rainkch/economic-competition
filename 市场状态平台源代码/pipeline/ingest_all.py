"""Multi-Source Adapter Pattern Ingestion Pipeline for all 5 Competition Datasets."""
from __future__ import annotations

import json
import re
import time
import zipfile
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd

from pipeline.cleaner_core import (
    build_repair_suggestions,
    clean_series,
    detect_topics,
    score_sentiment_series,
    sha256_bytes,
    sha256_file,
    strip_html,
)
from pipeline.database import (
    DB_PATH,
    MINIO_MIRROR_DIR,
    RAW_DIR,
    db_cursor,
    init_database,
)


class BaseSourceAdapter(ABC):
    category: str = "generic"

    def __init__(self, batch_id: str, raw_dir: Path = RAW_DIR, db_path: Path = DB_PATH):
        self.batch_id = batch_id
        self.raw_dir = raw_dir
        self.db_path = db_path

    def record_dq(
        self,
        cur,
        source_file: str,
        file_hash: str,
        input_rows: int,
        accepted_rows: int,
        quarantined_rows: int = 0,
        duplicate_rows: int = 0,
        missing_gaps: int = 0,
        bad_reasons: Dict[str, int] | None = None,
    ) -> None:
        comp = round(100.0 * accepted_rows / max(input_rows, 1), 4)
        if quarantined_rows > 0 and comp >= 100.0:
            comp = 99.9999
        suggestions = build_repair_suggestions(
            input_rows, quarantined_rows, duplicate_rows, missing_gaps, bad_reasons
        )
        cur.execute(
            """
            INSERT INTO dq_audit_report
            (batch_id, dataset_category, source_file, source_sha256, input_rows,
             accepted_rows, quarantined_rows, duplicate_rows, missing_gaps,
             completeness_pct, repair_suggestion)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                self.batch_id,
                self.category,
                source_file,
                file_hash,
                int(input_rows),
                int(accepted_rows),
                int(quarantined_rows),
                int(duplicate_rows),
                int(missing_gaps),
                float(comp),
                json.dumps(suggestions, ensure_ascii=False),
            ),
        )

    @abstractmethod
    def ingest(self) -> Dict[str, Any]:
        raise NotImplementedError


class AssetPriceAdapter(BaseSourceAdapter):
    """Dataset 1: 目标资产价格变量/ (代码对照.csv + 39 global asset CSVs)."""

    category = "price"

    def ingest(self) -> Dict[str, Any]:
        price_dir = self.raw_dir / "目标资产价格变量"
        code_map_path = price_dir / "代码对照.csv"
        code_map = pd.read_csv(code_map_path)
        meta_by_name: Dict[str, Dict[str, Any]] = {}
        for _, r in code_map.iterrows():
            meta_by_name[str(r["名称"]).strip()] = {
                "asset_class": str(r["大类"]).strip(),
                "asset_code": str(r["Wind代码"]).strip(),
                "field_type": str(r["字段"]).strip(),
                "trading_calendar": str(r["交易日历"]).strip(),
                "remark": str(r.get("备注", "") or "").strip(),
            }

        total_rows = 0
        files_processed = 0
        with db_cursor(self.db_path) as cur:
            cur.execute("DELETE FROM dwd_asset_price")
            cur.execute("DELETE FROM dim_asset")
            self.record_dq(
                cur,
                "目标资产价格变量/代码对照.csv",
                sha256_file(code_map_path),
                len(code_map),
                len(code_map),
            )

            for csv_path in sorted(price_dir.glob("*.csv")):
                if csv_path.name == "代码对照.csv":
                    continue
                asset_name = csv_path.stem.strip()
                meta = meta_by_name.get(
                    asset_name,
                    {
                        "asset_class": "其他",
                        "asset_code": asset_name,
                        "field_type": "close",
                        "trading_calendar": "",
                        "remark": "",
                    },
                )
                df = pd.read_csv(csv_path)
                date_col = df.columns[0]
                val_col = df.columns[1]
                is_yield = meta["field_type"].lower() == "yield" or "yield" in val_col.lower()
                kind = "国债收益率" if is_yield else "价格"
                unit = "百分数（2 表示 2%）" if is_yield else "指数点/美元"

                good, bad, copies, gaps = clean_series(df, date_col, val_col, meta["asset_code"], kind, unit)
                good = good.sort_values("日期").reset_index(drop=True)
                if is_yield:
                    good["daily_return"] = good["数值"].diff()  # yield change in percentage points
                else:
                    good["daily_return"] = good["数值"].pct_change(fill_method=None)

                rows_to_insert = [
                    (
                        str(r["日期"]),
                        meta["asset_code"],
                        asset_name,
                        meta["asset_class"],
                        "yield" if is_yield else "close",
                        float(r["数值"]),
                        None if pd.isna(r["daily_return"]) or not np.isfinite(r["daily_return"]) else float(r["daily_return"]),
                    )
                    for _, r in good.iterrows()
                ]
                cur.executemany(
                    """
                    INSERT OR REPLACE INTO dwd_asset_price
                    (trade_date, asset_code, asset_name, asset_class, field_type, value, daily_return)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_insert,
                )
                cur.execute(
                    """
                    INSERT OR REPLACE INTO dim_asset
                    (asset_code, asset_name, asset_class, field_type, trading_calendar,
                     start_date, end_date, record_count, remark)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        meta["asset_code"],
                        asset_name,
                        meta["asset_class"],
                        "yield" if is_yield else "close",
                        meta["trading_calendar"],
                        str(good["日期"].min()) if not good.empty else None,
                        str(good["日期"].max()) if not good.empty else None,
                        len(good),
                        meta["remark"],
                    ),
                )
                bad_reasons = bad["原因"].value_counts().to_dict() if not bad.empty else None
                if not bad.empty:
                    q_rows = [
                        (self.batch_id, self.category, f"目标资产价格变量/{csv_path.name}", int(r["源行号"]), str(r["原始日期"]), str(r["原始值"]), str(r["原因"]))
                        for _, r in bad.head(20).iterrows()
                    ]
                    cur.executemany(
                        "INSERT INTO dq_quarantine_sample (batch_id, dataset_category, source_file, source_row, raw_date, raw_value, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        q_rows,
                    )
                self.record_dq(
                    cur,
                    f"目标资产价格变量/{csv_path.name}",
                    sha256_file(csv_path),
                    len(df),
                    len(good),
                    len(bad),
                    len(copies),
                    len(gaps),
                    bad_reasons,
                )
                total_rows += len(good)
                files_processed += 1

        return {"files": files_processed + 1, "accepted_rows": total_rows}


class DerivedIndicatorAdapter(BaseSourceAdapter):
    """Dataset 2: 指标集1_数据.xlsx (31 sheets X01-X31) + 商品期货日成交额.xlsx."""

    category = "derived"

    def ingest(self) -> Dict[str, Any]:
        ind_path = self.raw_dir / "指标集1_数据.xlsx"
        fut_path = self.raw_dir / "商品期货日成交额.xlsx"
        ind_hash = sha256_file(ind_path)
        fut_hash = sha256_file(fut_path)

        total_rows = 0
        sheets_count = 0
        with db_cursor(self.db_path) as cur:
            cur.execute("DELETE FROM dwd_derived_indicator")

            xl = pd.ExcelFile(ind_path, engine="openpyxl")
            for sheet in xl.sheet_names:
                df = pd.read_excel(xl, sheet_name=sheet)
                if df.empty or len(df.columns) < 2:
                    continue
                date_col = df.columns[0]
                sheet_in = 0
                sheet_ok = 0
                sheet_bad = 0
                sheet_dup = 0
                batch_rows: List[Tuple[str, str, str, float, str]] = []
                for val_col in df.columns[1:]:
                    sub = df[[date_col, val_col]].dropna(subset=[val_col])
                    if sub.empty:
                        continue
                    good, bad, copies, _ = clean_series(
                        sub, date_col, val_col, f"{sheet}_{val_col}", "宏观指标", "脱敏指标"
                    )
                    sheet_in += len(sub)
                    sheet_ok += len(good)
                    sheet_bad += len(bad)
                    sheet_dup += len(copies)
                    if not bad.empty:
                        q_rows = [
                            (self.batch_id, self.category, f"指标集1_数据.xlsx[{sheet}]", int(r["源行号"]), str(r["原始日期"]), str(r["原始值"]), str(r["原因"]))
                            for _, r in bad.head(10).iterrows()
                        ]
                        cur.executemany(
                            "INSERT INTO dq_quarantine_sample (batch_id, dataset_category, source_file, source_row, raw_date, raw_value, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            q_rows,
                        )
                    for _, r in good.iterrows():
                        batch_rows.append((str(r["日期"]), str(sheet), str(val_col), float(r["数值"]), "脱敏指标"))
                if batch_rows:
                    cur.executemany(
                        """
                        INSERT OR REPLACE INTO dwd_derived_indicator
                        (trade_date, sheet_name, series_name, value, unit)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        batch_rows,
                    )
                self.record_dq(
                    cur,
                    f"指标集1_数据.xlsx[{sheet}]",
                    ind_hash,
                    sheet_in,
                    sheet_ok,
                    sheet_bad,
                    sheet_dup,
                )
                total_rows += sheet_ok
                sheets_count += 1

            # 商品期货日成交额.xlsx
            fut_df = pd.read_excel(fut_path, engine="openpyxl")
            good_f, bad_f, dup_f, _ = clean_series(
                fut_df, fut_df.columns[0], fut_df.columns[1], "FUTURES_TURNOVER", "宏观指标", "万亿元"
            )
            fut_rows = [
                (str(r["日期"]), "商品期货日成交额", "成交额（万亿元）", float(r["数值"]), "万亿元")
                for _, r in good_f.iterrows()
            ]
            cur.executemany(
                """
                INSERT OR REPLACE INTO dwd_derived_indicator
                (trade_date, sheet_name, series_name, value, unit)
                VALUES (?, ?, ?, ?, ?)
                """,
                fut_rows,
            )
            self.record_dq(
                cur,
                "商品期货日成交额.xlsx",
                fut_hash,
                len(fut_df),
                len(good_f),
                len(bad_f),
                len(dup_f),
            )
            total_rows += len(good_f)

        return {"sheets": sheets_count + 1, "accepted_rows": total_rows}


class MacroCalendarAdapter(BaseSourceAdapter):
    """Dataset 3: 日历数据.xlsx (~180k global macro events)."""

    category = "calendar"

    def ingest(self) -> Dict[str, Any]:
        cal_path = self.raw_dir / "日历数据.xlsx"
        cal_hash = sha256_file(cal_path)
        df = pd.read_excel(cal_path, engine="openpyxl")
        input_rows = len(df)

        dates = pd.to_datetime(df["OccurDate"], errors="coerce").dt.strftime("%Y-%m-%d")
        former = pd.to_numeric(df["IndicatorFormer"], errors="coerce")
        forecast = pd.to_numeric(df["IndicatorForecast"], errors="coerce")
        fact = pd.to_numeric(df["IndicatorFact"], errors="coerce")
        surprise = fact - forecast
        country = pd.to_numeric(df["HomeCountry"], errors="coerce").fillna(-1).astype(int)

        valid_mask = dates.notna() & df["IndicatorName"].notna()
        clean_df = pd.DataFrame(
            {
                "occur_date": dates[valid_mask],
                "occur_time": df.loc[valid_mask, "OccurTime"].fillna("").astype(str),
                "country_code": country[valid_mask],
                "indicator_name": df.loc[valid_mask, "IndicatorName"].astype(str).str.strip(),
                "former_val": former[valid_mask],
                "forecast_val": forecast[valid_mask],
                "fact_val": fact[valid_mask],
                "surprise": surprise[valid_mask],
            }
        )

        def _num(v):
            return None if pd.isna(v) or not np.isfinite(v) else float(v)

        rows = [
            (
                r.occur_date,
                r.occur_time,
                int(r.country_code),
                r.indicator_name,
                _num(r.former_val),
                _num(r.forecast_val),
                _num(r.fact_val),
                _num(r.surprise),
            )
            for r in clean_df.itertuples(index=False)
        ]

        with db_cursor(self.db_path) as cur:
            cur.execute("DELETE FROM dwd_macro_calendar")
            cur.executemany(
                """
                INSERT INTO dwd_macro_calendar
                (occur_date, occur_time, country_code, indicator_name,
                 former_val, forecast_val, fact_val, surprise)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            bad_cal = df.loc[~valid_mask].head(20)
            if not bad_cal.empty:
                cur.executemany(
                    "INSERT INTO dq_quarantine_sample (batch_id, dataset_category, source_file, source_row, raw_date, raw_value, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        (self.batch_id, self.category, "日历数据.xlsx", int(idx) + 2, str(r.get("OccurDate", "")), str(r.get("IndicatorName", "")), "日期或指标名称缺失")
                        for idx, r in bad_cal.iterrows()
                    ],
                )
            self.record_dq(
                cur,
                "日历数据.xlsx",
                cal_hash,
                input_rows,
                len(rows),
                input_rows - len(rows),
            )

        return {"accepted_rows": len(rows)}


class NewsSentimentAdapter(BaseSourceAdapter):
    """Dataset 4: 新闻.zip (900k) + 科技.csv (40k X tweets) + 公众号.xlsx (7,218)."""

    category = "news"

    def ingest(self) -> Dict[str, Any]:
        summary: Dict[str, int] = {}
        with db_cursor(self.db_path) as cur:
            cur.execute("DELETE FROM dws_sentiment_daily WHERE source_type IN ('news', 'tech_x', 'wechat')")
            cur.execute("DELETE FROM dwd_news_full")
            cur.execute("DELETE FROM dwd_news_sample")
            cur.execute("DELETE FROM dwd_tech_full")
            cur.execute("DELETE FROM dwd_tech_sample")
            cur.execute("DELETE FROM dwd_wechat_articles")

            # 4.1 Stream-scan 新闻.zip (1.9GB uncompressed, headerless CSV)
            news_zip = self.raw_dir / "新闻.zip"
            news_hash = sha256_file(news_zip)
            daily_agg: Dict[str, List[float]] = {}  # date -> [count, sum_sent, pos_cnt, neg_cnt]
            sample_rows: List[Tuple] = []
            news_in = 0
            news_ok = 0

            with zipfile.ZipFile(news_zip) as nz:
                csv_name = [i.filename for i in nz.infolist() if i.filename.lower().endswith(".csv")][0]
                with nz.open(csv_name) as f:
                    for chunk in pd.read_csv(
                        f,
                        header=None,
                        usecols=[0, 1, 2, 3, 6, 9],
                        names=["news_id", "title", "content", "source", "stocks_json", "publish_date"],
                        dtype=str,
                        chunksize=60_000,
                        on_bad_lines="skip",
                    ):
                        news_in += len(chunk)
                        d_clean = chunk["publish_date"].astype(str).str.slice(0, 10)
                        valid = d_clean.str.fullmatch(r"\d{4}-\d{2}-\d{2}") & chunk["title"].notna()
                        if (~valid).any():
                            bad_news = chunk.loc[~valid].head(10)
                            cur.executemany(
                                "INSERT INTO dq_quarantine_sample (batch_id, dataset_category, source_file, source_row, raw_date, raw_value, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                [
                                    (self.batch_id, self.category, "新闻.zip/无标题.csv", int(idx) + 1, str(r.get("publish_date", ""))[:40], str(r.get("title", ""))[:80], "发布日期格式异常或标题为空")
                                    for idx, r in bad_news.iterrows()
                                ],
                            )
                        sub = chunk.loc[valid].copy()
                        if sub.empty:
                            continue
                        sub["d"] = d_clean.loc[valid]
                        scores = score_sentiment_series(sub["title"], lang="zh")
                        sub["sent"] = scores
                        news_ok += len(sub)

                        grp = sub.groupby("d")["sent"].agg(
                            cnt="count",
                            s_sum="sum",
                            pos=lambda x: int((x > 0).sum()),
                            neg=lambda x: int((x < 0).sum()),
                        )
                        for dt, r in grp.iterrows():
                            acc = daily_agg.setdefault(str(dt), [0, 0.0, 0, 0])
                            acc[0] += int(r["cnt"])
                            acc[1] += float(r["s_sum"])
                            acc[2] += int(r["pos"])
                            acc[3] += int(r["neg"])

                        # Clean HTML tags from news body content and stream-insert ALL valid rows into dwd_news_full
                        clean_content = (
                            sub["content"]
                            .fillna("")
                            .astype(str)
                            .str.replace(r"<[^>]+>", " ", regex=True)
                            .str.replace(r"\s+", " ", regex=True)
                            .str.strip()
                            .str.slice(0, 800)
                        )
                        sub["clean_content"] = clean_content
                        cur.executemany(
                            """
                            INSERT INTO dwd_news_full
                            (news_id, publish_date, title, content, source, stocks_json, sentiment_score)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            [
                                (
                                    str(r.news_id or "")[:40],
                                    str(r.d),
                                    str(r.title)[:240],
                                    str(r.clean_content),
                                    str(r.source or "")[:80],
                                    str(r.stocks_json or "")[:160],
                                    float(r.sent),
                                )
                                for r in sub.itertuples(index=False)
                            ],
                        )

                        # Keep representative high-signal sample (capped at 1,500)
                        if len(sample_rows) < 1500:
                            hi = sub.loc[sub["sent"].abs() > 0].head(120)
                            if hi.empty:
                                hi = sub.head(30)
                            for r in hi.itertuples(index=False):
                                if len(sample_rows) >= 1500:
                                    break
                                sample_rows.append(
                                    (
                                        str(r.news_id or ""),
                                        str(r.d),
                                        str(r.title)[:240],
                                        str(r.source or "")[:80],
                                        str(r.stocks_json or "")[:200],
                                        float(r.sent),
                                        str(r.title)[:240],
                                    )
                                )

            news_daily_rows = [
                (
                    dt,
                    "news",
                    int(v[0]),
                    round(v[1] / max(v[0], 1), 4),
                    round(v[2] / max(v[0], 1), 4),
                    round(v[3] / max(v[0], 1), 4),
                    float(v[0]),
                )
                for dt, v in sorted(daily_agg.items())
            ]
            cur.executemany(
                """
                INSERT OR REPLACE INTO dws_sentiment_daily
                (trade_date, source_type, doc_count, avg_sentiment, pos_ratio, neg_ratio, engagement_score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                news_daily_rows,
            )
            cur.executemany(
                """
                INSERT INTO dwd_news_sample
                (news_id, publish_date, title, source, stocks_json, sentiment_score, snippet)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                sample_rows,
            )
            cur.execute("INSERT INTO dwd_news_fts(dwd_news_fts) VALUES('rebuild')")
            self.record_dq(cur, "新闻.zip/无标题.csv", news_hash, news_in, news_ok, news_in - news_ok)
            summary["news_rows"] = news_ok

            # 4.2 科技.csv (~40k overseas X/Twitter posts)
            tech_path = self.raw_dir / "科技.csv"
            tech_hash = sha256_file(tech_path)
            tech_df = pd.read_csv(
                tech_path,
                usecols=["tweet_id", "author_display_name", "user_name", "text", "created_at_twitter", "like_count", "retweet_count", "view_count"],
                low_memory=False,
            )
            tech_in = len(tech_df)
            t_dates = pd.to_datetime(tech_df["created_at_twitter"], errors="coerce").dt.strftime("%Y-%m-%d")
            t_valid = t_dates.notna() & tech_df["text"].notna()
            t_sub = tech_df.loc[t_valid].copy()
            t_sub["d"] = t_dates.loc[t_valid]
            t_sub["sent"] = score_sentiment_series(t_sub["text"], lang="en")
            for col in ("like_count", "retweet_count", "view_count"):
                t_sub[col] = pd.to_numeric(t_sub[col], errors="coerce").fillna(0).astype(int)
            t_sub["eng"] = t_sub["like_count"] + 2 * t_sub["retweet_count"] + 0.01 * t_sub["view_count"]

            t_grp = t_sub.groupby("d").agg(
                cnt=("sent", "count"),
                avg_s=("sent", "mean"),
                pos=("sent", lambda x: float((x > 0).mean())),
                neg=("sent", lambda x: float((x < 0).mean())),
                eng=("eng", "sum"),
            )
            cur.executemany(
                """
                INSERT OR REPLACE INTO dws_sentiment_daily
                (trade_date, source_type, doc_count, avg_sentiment, pos_ratio, neg_ratio, engagement_score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (str(dt), "tech_x", int(r.cnt), round(float(r.avg_s), 4), round(float(r.pos), 4), round(float(r.neg), 4), round(float(r.eng), 2))
                    for dt, r in t_grp.iterrows()
                ],
            )
            # Persist ALL ~41k tech tweets into dwd_tech_full
            cur.executemany(
                """
                INSERT INTO dwd_tech_full
                (tweet_id, publish_date, author, text, like_count, retweet_count, view_count, sentiment_score)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(r.tweet_id),
                        str(r.d),
                        str(r.author_display_name or r.user_name or "")[:80],
                        str(r.text)[:400],
                        int(r.like_count),
                        int(r.retweet_count),
                        int(r.view_count),
                        float(r.sent),
                    )
                    for r in t_sub.itertuples(index=False)
                ],
            )
            top_tweets = t_sub.sort_values("eng", ascending=False).head(1000)
            cur.executemany(
                """
                INSERT INTO dwd_tech_sample
                (tweet_id, publish_date, author, text, like_count, retweet_count, view_count, sentiment_score)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(r.tweet_id),
                        str(r.d),
                        str(r.author_display_name or r.user_name or "")[:80],
                        str(r.text)[:400],
                        int(r.like_count),
                        int(r.retweet_count),
                        int(r.view_count),
                        float(r.sent),
                    )
                    for r in top_tweets.itertuples(index=False)
                ],
            )
            self.record_dq(cur, "科技.csv", tech_hash, tech_in, len(t_sub), tech_in - len(t_sub))
            summary["tech_rows"] = len(t_sub)

            # 4.3 公众号.xlsx (ALL 7,218 macro WeChat articles)
            gzh_path = self.raw_dir / "公众号.xlsx"
            gzh_hash = sha256_file(gzh_path)
            gzh_df = pd.read_excel(gzh_path, engine="openpyxl")
            gzh_in = len(gzh_df)
            g_dates = pd.to_datetime(gzh_df["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
            g_valid = g_dates.notna() & gzh_df["文章标题"].notna()
            g_sub = gzh_df.loc[g_valid].copy()
            g_sub["d"] = g_dates.loc[g_valid]
            g_sub["sent"] = score_sentiment_series(g_sub["文章标题"], lang="zh")

            g_grp = g_sub.groupby("d")["sent"].agg(
                cnt="count",
                avg_s="mean",
                pos=lambda x: float((x > 0).mean()),
                neg=lambda x: float((x < 0).mean()),
            )
            cur.executemany(
                """
                INSERT OR REPLACE INTO dws_sentiment_daily
                (trade_date, source_type, doc_count, avg_sentiment, pos_ratio, neg_ratio, engagement_score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (str(dt), "wechat", int(r.cnt), round(float(r.avg_s), 4), round(float(r.pos), 4), round(float(r.neg), 4), float(r.cnt))
                    for dt, r in g_grp.iterrows()
                ],
            )
            cur.executemany(
                """
                INSERT INTO dwd_wechat_articles
                (publish_date, title, account_name, url, sentiment_score)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(r.d),
                        str(r.文章标题)[:260],
                        str(r.相关方 or "")[:80],
                        str(r.链接 or "")[:400],
                        float(r.sent),
                    )
                    for r in g_sub.itertuples(index=False)
                ],
            )
            self.record_dq(cur, "公众号.xlsx", gzh_hash, gzh_in, len(g_sub), gzh_in - len(g_sub))
            summary["wechat_rows"] = len(g_sub)

        return summary


class ResearchReportAdapter(BaseSourceAdapter):
    """Dataset 5: 全球资金信息摘要.zip (~1,000 anonymized institutional Markdown reports)."""

    category = "report"

    def ingest(self) -> Dict[str, Any]:
        rep_zip = self.raw_dir / "全球资金信息摘要.zip"
        rep_hash = sha256_file(rep_zip)
        MINIO_MIRROR_DIR.mkdir(parents=True, exist_ok=True)

        rows: List[Tuple] = []
        daily_scores: Dict[str, List[float]] = {}

        with zipfile.ZipFile(rep_zip) as rz:
            md_infos = [i for i in rz.infolist() if i.filename.lower().endswith(".md")]
            for info in md_infos:
                raw_bytes = rz.read(info)
                text = raw_bytes.decode("utf-8", errors="replace")
                stem = Path(info.filename).stem
                # Format: YYYY-MM-DD-机构X-标题
                m = re.match(r"^(\d{4}-\d{2}-\d{2})-([^-]+)-(.*)$", stem)
                if m:
                    r_date, inst, title = m.group(1), m.group(2), m.group(3)
                else:
                    r_date, inst, title = "2024-01-01", "匿名机构", stem

                object_key = f"{r_date}_{sha256_bytes(raw_bytes)[:10]}.md"
                from services.common.storage_adapters import upload_report_object

                upload_report_object(object_key, raw_bytes, MINIO_MIRROR_DIR)

                sent = float(score_sentiment_series(pd.Series([title + " " + text[:1200]]), lang="zh")[0])
                topics = detect_topics(title + " " + text[:1000])
                preview = re.sub(r"\s+", " ", text).strip()[:280]

                rows.append(
                    (
                        r_date,
                        inst,
                        title[:240],
                        object_key,
                        json.dumps(topics, ensure_ascii=False),
                        sent,
                        len(text),
                        preview,
                    )
                )
                daily_scores.setdefault(r_date, []).append(sent)

        with db_cursor(self.db_path) as cur:
            cur.execute("DELETE FROM dwd_research_reports")
            cur.execute("DELETE FROM dws_sentiment_daily WHERE source_type = 'report'")
            cur.executemany(
                """
                INSERT OR REPLACE INTO dwd_research_reports
                (report_date, institution, title, object_key, topics_json,
                 sentiment_score, char_count, summary_preview)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            cur.executemany(
                """
                INSERT OR REPLACE INTO dws_sentiment_daily
                (trade_date, source_type, doc_count, avg_sentiment, pos_ratio, neg_ratio, engagement_score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        dt,
                        "report",
                        len(vals),
                        round(float(np.mean(vals)), 4),
                        round(float(np.mean([v > 0 for v in vals])), 4),
                        round(float(np.mean([v < 0 for v in vals])), 4),
                        float(len(vals)),
                    )
                    for dt, vals in sorted(daily_scores.items())
                ],
            )
            self.record_dq(cur, "全球资金信息摘要.zip", rep_hash, len(md_infos), len(rows))

        return {"reports": len(rows)}


# Table-level lineage, one edge per real read/write in pipeline/ and services/. Update it with the code.
LINEAGE_EDGES = [
    ("目标资产价格变量(40 CSV)", "RAW", "dwd_asset_price", "DWD", "日期正则校验、同日冲突隔离、收益率计算与SHA256归档"),
    ("日历数据(18万宏观事件)", "RAW", "dwd_macro_calendar", "DWD", "时间标准化与宏观预期差(Fact - Forecast)计算"),
    ("指标集1(31表)+期货成交额", "RAW", "dwd_derived_indicator", "DWD", "多工作表展开、脱敏指标标准化清洗"),
    ("新闻(90万)", "RAW", "dwd_news_full", "DWD", "流式分块全量落库与 FTS5 全文索引"),
    ("科技X(4万)", "RAW", "dwd_tech_full", "DWD", "推文清洗与互动量解析"),
    ("公众号(7218)", "RAW", "dwd_wechat_articles", "DWD", "文章标题、账号与发布日期清洗"),
    ("全球资金信息摘要(1000 MD)", "RAW", "dwd_research_reports", "DWD", "原文落 MinIO 对象存储，解析机构、日期与主题标签"),
    ("dwd_news_full", "DWD", "dws_sentiment_daily", "DWS", "中文金融词典情绪打分，按日聚合"),
    ("dwd_tech_full", "DWD", "dws_sentiment_daily", "DWS", "英文金融词典情绪打分，按日聚合"),
    ("dwd_wechat_articles", "DWD", "dws_sentiment_daily", "DWS", "中文金融词典情绪打分，按日聚合"),
    ("dwd_research_reports", "DWD", "dws_sentiment_daily", "DWS", "研报情绪打分，按日聚合"),
    ("dwd_asset_price", "DWD", "dws_daily_features", "DWS", "跨资产滚动动量、波动率、利差与相关性"),
    ("dwd_macro_calendar", "DWD", "dws_daily_features", "DWS", "宏观意外指数"),
    ("dwd_derived_indicator", "DWD", "dws_daily_features", "DWS", "脱敏指标 PCA 与期货成交额特征"),
    ("dws_sentiment_daily", "DWS", "dws_daily_features", "DWS", "日频情绪特征"),
    ("dwd_asset_price", "DWD", "ads_quadrant_daily", "ADS", "2×2 增长×通胀轴的行情输入"),
    ("dwd_macro_calendar", "DWD", "ads_quadrant_daily", "ADS", "2×2 增长×通胀轴的宏观输入(按发布日对齐)"),
    ("dws_daily_features", "DWS", "ads_market_regime", "ADS", "GMM+马尔可夫平滑无监督状态识别与LightGBM特征归因"),
    ("dws_daily_features", "DWS", "ads_fusion_signal", "ADS", "滚动训练，按可用日期融合五类风险分"),
    ("dwd_news_full", "DWD", "ads_fusion_signal", "ADS", "新闻句法与叙事因子"),
    ("dwd_wechat_articles", "DWD", "ads_fusion_signal", "ADS", "宏观公众号语用因子"),
    ("dwd_research_reports", "DWD", "ads_fusion_signal", "ADS", "研报资金流量级"),
    ("dwd_tech_full", "DWD", "ads_fusion_signal", "ADS", "海外科技文本与互动度"),
    ("ads_fusion_signal", "ADS", "配置建议 / REST API", "API", "当日配置倾斜与逐日回放"),
    ("ads_quadrant_daily", "ADS", "配置建议 / REST API", "API", "2×2 状态权重参与双模型融合"),
    ("ads_market_regime", "ADS", "配置建议 / REST API", "API", "GMM 状态权重参与双模型融合"),
    ("ads_quadrant_daily", "ADS", "alert_event / 预警", "API", "2×2 状态类预警规则"),
    ("ads_market_regime", "ADS", "alert_event / 预警", "API", "GMM 状态类预警规则"),
    ("dws_daily_features", "DWS", "alert_event / 预警", "API", "JSON 可配置因子阈值规则"),
]


def seed_lineage_and_rules(db_path: Path = DB_PATH) -> None:
    default_rules = [
        (
            "R_REGIME_RISK_OFF",
            "市场切换至 Risk-Off 避险危机状态",
            "CRITICAL",
            {"metric": "regime_id", "op": "==", "threshold": 3, "min_confidence": 0.65, "cep_window_days": 2},
        ),
        (
            "R_VOL_SPIKE_HS300",
            "沪深300 20日年化波动率突破高危阈值 (>28%)",
            "WARNING",
            {"metric": "hs300_vol20", "op": ">", "threshold": 0.28},
        ),
        (
            "R_VOL_SPIKE_SPX",
            "标普500 20日年化波动率异常抬升 (>25%)",
            "WARNING",
            {"metric": "spx_vol20", "op": ">", "threshold": 0.25},
        ),
        (
            "R_CN_US_SPREAD_EXTREME",
            "中美10年期国债利差深度倒挂 (<-2.0%)",
            "WARNING",
            {"metric": "cn_us_10y_spread", "op": "<", "threshold": -2.0},
        ),
        (
            "R_GOLD_SAFE_HAVEN",
            "黄金20日避险涨幅显著 (>8%) 且权益承压",
            "INFO",
            {"metric": "gold_mom20", "op": ">", "threshold": 0.08},
        ),
    ]
    with db_cursor(db_path) as cur:
        cur.execute("DELETE FROM data_lineage")
        cur.executemany(
            """
            INSERT INTO data_lineage (source_node, source_layer, target_node, target_layer, transform_desc)
            VALUES (?, ?, ?, ?, ?)
            """,
            LINEAGE_EDGES,
        )
        for code, name, sev, cond in default_rules:
            cur.execute(
                """
                INSERT OR IGNORE INTO alert_rule (rule_code, rule_name, severity, condition_json, enabled)
                VALUES (?, ?, ?, ?, 1)
                """,
                (code, name, sev, json.dumps(cond, ensure_ascii=False)),
            )


def mirror_warehouse(db_path: Path) -> Dict[str, Any]:
    results = {}
    # Mirror to MySQL & ClickHouse when running in STORAGE_MODE=docker
    from services.common.storage_adapters import is_docker_mode, sync_metadata_to_mysql, sync_prices_to_clickhouse

    if is_docker_mode():
        with db_cursor(db_path) as cur:
            dim_rows = [
                tuple(r)
                for r in cur.execute(
                    "SELECT asset_code, asset_name, asset_class, field_type, trading_calendar, start_date, end_date, record_count, remark FROM dim_asset"
                ).fetchall()
            ]
            price_rows = [
                tuple(r)
                for r in cur.execute(
                    "SELECT trade_date, asset_code, asset_name, asset_class, field_type, value, daily_return FROM dwd_asset_price"
                ).fetchall()
            ]
        results["mysql_mirror"] = sync_metadata_to_mysql(dim_rows, db_path=db_path)
        results["clickhouse_mirror"] = sync_prices_to_clickhouse(price_rows, db_path=db_path)
        print(f"[INGEST] DOCKER MIRROR -> MySQL={results['mysql_mirror']} | ClickHouse={results['clickhouse_mirror']}")

    return results


def run_full_ingestion(raw_dir: Path = RAW_DIR, db_path: Path = DB_PATH) -> Dict[str, Any]:
    t0 = time.perf_counter()
    init_database(db_path)
    batch_id = datetime.now().strftime("BATCH-%Y%m%d-%H%M%S")
    with db_cursor(db_path) as cur:
        cur.execute("DELETE FROM dq_audit_report")
        cur.execute("DELETE FROM dq_quarantine_sample")

    results: Dict[str, Any] = {"batch_id": batch_id}
    for adapter_cls in (
        AssetPriceAdapter,
        DerivedIndicatorAdapter,
        MacroCalendarAdapter,
        NewsSentimentAdapter,
        ResearchReportAdapter,
    ):
        adapter = adapter_cls(batch_id=batch_id, raw_dir=raw_dir, db_path=db_path)
        t_step = time.perf_counter()
        res = adapter.ingest()
        res["elapsed_sec"] = round(time.perf_counter() - t_step, 2)
        results[adapter.category] = res
        print(f"[INGEST] {adapter.category:<10} -> {res}")

    seed_lineage_and_rules(db_path)

    results.update(mirror_warehouse(db_path))

    results["total_elapsed_sec"] = round(time.perf_counter() - t0, 2)
    print(f"[INGEST] ALL 5 DATASETS COMPLETE in {results['total_elapsed_sec']}s")
    return results


if __name__ == "__main__":
    run_full_ingestion()
