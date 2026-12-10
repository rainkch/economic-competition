"""Feishu Robot Webhook Alert Notification & Dispatch Audit Engine.

- Zero email/SMTP dependencies and zero hardcoded credentials.
- Supports per-target Feishu Webhook URL (+ optional HMAC-SHA256 sign secret) or global FEISHU_WEBHOOK_URL (.env).
- Non-blocking background dispatch so real-time streaming latency (<2ms) is never impacted.
- Built-in 5-minute cooldown per (alert_code, webhook_url) to avoid alert storms.
- Graceful DRY_RUN audit fallback when no Feishu Webhook is configured yet.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv

from pipeline.database import DB_PATH, PROJECT_ROOT, db_cursor, get_connection

_ENV_FILE = PROJECT_ROOT / ".env"
if _ENV_FILE.exists():
    load_dotenv(_ENV_FILE, override=False)

SEVERITY_RANK = {"INFO": 1, "WARNING": 2, "CRITICAL": 3}
FEISHU_URL_RE = re.compile(r"^https://open\.(feishu\.cn|larksuite\.com)/open-apis/bot/v2/hook/[A-Za-z0-9\-_]+$")
COOLDOWN_SECONDS = 300.0
_cooldown_lock = threading.Lock()
_last_sent: Dict[tuple, float] = {}


def _mask_webhook(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        return "(未配置 FEISHU_WEBHOOK_URL)"
    if len(clean) > 46:
        return clean[:38] + "..." + clean[-6:]
    return "(已配置)"


def ensure_notify_tables(db_path: Path = DB_PATH) -> None:
    with db_cursor(db_path) as cur:
        # Clean up legacy email-coupled recipient table if present
        cur.execute("DROP TABLE IF EXISTS alert_recipient")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_feishu_target (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                feishu_webhook TEXT NOT NULL UNIQUE,
                feishu_secret TEXT NOT NULL DEFAULT '',
                min_severity TEXT NOT NULL DEFAULT 'WARNING',
                enabled INTEGER NOT NULL DEFAULT 1,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_feishu_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alert_code TEXT NOT NULL,
                severity TEXT NOT NULL,
                title TEXT NOT NULL,
                recipient_name TEXT NOT NULL,
                webhook_masked TEXT NOT NULL DEFAULT '',
                channel TEXT NOT NULL DEFAULT 'feishu',
                status TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )


def feishu_status(db_path: Path = DB_PATH) -> Dict[str, Any]:
    url = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
    secret = os.getenv("FEISHU_WEBHOOK_SECRET", "").strip()
    env_configured = bool(url and FEISHU_URL_RE.fullmatch(url))
    target_count = 0
    try:
        ensure_notify_tables(db_path)
        conn = get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM alert_feishu_target WHERE is_deleted = 0 AND enabled = 1"
            ).fetchone()
            target_count = int(row[0] or 0) if row else 0
        finally:
            conn.close()
    except Exception:
        target_count = 0
    configured = env_configured or (target_count > 0)
    return {
        "configured": configured,
        "env_configured": env_configured,
        "active_targets": target_count,
        "mode": "FEISHU_LIVE" if configured else "DRY_RUN",
        "webhook_masked": _mask_webhook(url) if env_configured else (
            f"已配置 {target_count} 个飞书机器人" if target_count > 0 else "(未配置飞书 Webhook)"
        ),
        "signed": bool(secret),
    }


def list_recipients(db_path: Path = DB_PATH) -> Dict[str, Any]:
    ensure_notify_tables(db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT id, name, feishu_webhook, feishu_secret, min_severity, enabled, created_at, updated_at "
            "FROM alert_feishu_target WHERE is_deleted = 0 ORDER BY id DESC"
        ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            wh = d.pop("feishu_webhook", "") or ""
            sec = d.pop("feishu_secret", "") or ""
            d["feishu_webhook_masked"] = _mask_webhook(wh)
            d["signed"] = bool(sec)
            items.append(d)
        return {"feishu": feishu_status(db_path), "items": items}
    finally:
        conn.close()


def upsert_recipient(
    name: str,
    feishu_webhook: str,
    min_severity: str = "WARNING",
    enabled: bool = True,
    feishu_secret: str = "",
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    ensure_notify_tables(db_path)
    clean_name = (name or "").strip()
    clean_wh = (feishu_webhook or "").strip()
    clean_sec = (feishu_secret or "").strip()
    sev = (min_severity or "WARNING").strip().upper()
    if not clean_name:
        raise ValueError("机器人/群组名称不能为空")
    if not clean_wh or not FEISHU_URL_RE.fullmatch(clean_wh):
        raise ValueError(
            "飞书机器人 Webhook 格式不正确，需为 https://open.feishu.cn/open-apis/bot/v2/hook/... 或 larksuite.com 官方链接"
        )
    if sev not in SEVERITY_RANK:
        raise ValueError("min_severity 必须为 INFO / WARNING / CRITICAL")
    with db_cursor(db_path) as cur:
        cur.execute(
            """
            INSERT INTO alert_feishu_target (name, feishu_webhook, feishu_secret, min_severity, enabled, is_deleted, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, datetime('now'))
            ON CONFLICT(feishu_webhook) DO UPDATE SET
                name = excluded.name,
                feishu_secret = CASE WHEN excluded.feishu_secret != '' THEN excluded.feishu_secret ELSE alert_feishu_target.feishu_secret END,
                min_severity = excluded.min_severity,
                enabled = excluded.enabled,
                is_deleted = 0,
                updated_at = datetime('now')
            """,
            (clean_name, clean_wh, clean_sec, sev, 1 if enabled else 0),
        )
        row = cur.execute(
            "SELECT id, name, feishu_webhook, feishu_secret, min_severity, enabled, updated_at "
            "FROM alert_feishu_target WHERE feishu_webhook = ?",
            (clean_wh,),
        ).fetchone()
    d = dict(row)
    wh = d.pop("feishu_webhook", "") or ""
    sec = d.pop("feishu_secret", "") or ""
    d["feishu_webhook_masked"] = _mask_webhook(wh)
    d["signed"] = bool(sec)
    return d


def soft_delete_recipient(recipient_id: int, db_path: Path = DB_PATH) -> Dict[str, Any]:
    ensure_notify_tables(db_path)
    with db_cursor(db_path) as cur:
        res = cur.execute(
            "UPDATE alert_feishu_target SET is_deleted = 1, updated_at = datetime('now') WHERE id = ? AND is_deleted = 0",
            (recipient_id,),
        )
        if res.rowcount == 0:
            raise KeyError("飞书接收目标不存在")
    return {"status": "deleted", "id": recipient_id}


def list_dispatch_logs(limit: int = 30, db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    ensure_notify_tables(db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT id, alert_code, severity, title, recipient_name, webhook_masked, channel, status, detail, created_at "
            "FROM alert_feishu_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _send_feishu_card(
    webhook_url: str,
    alert_code: str,
    severity: str,
    title: str,
    detail: Dict[str, Any],
    recipient_name: str,
    target_secret: str = "",
) -> None:
    template = {"CRITICAL": "red", "WARNING": "orange", "INFO": "blue"}.get(severity, "blue")
    ts_str = detail.get("timestamp") or time.strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"**接收群组**：{recipient_name}",
        f"**规则编码**：`{alert_code}`",
        f"**触发时间**：{ts_str}",
    ] + [f"**{k}**：{v}" for k, v in detail.items() if k != "timestamp"]
    body: Dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": f"[{severity}] 金融市场状态预警 · {title}"},
                "template": template,
            },
            "elements": [
                {"tag": "markdown", "content": "\n".join(lines)},
                {
                    "tag": "note",
                    "elements": [
                        {"tag": "plain_text", "content": "国元·上科大 分布式金融市场状态监控平台 · 自动预警推送"}
                    ],
                },
            ],
        },
    }
    secret = (target_secret or "").strip() or os.getenv("FEISHU_WEBHOOK_SECRET", "").strip()
    if secret:
        ts_int = str(int(time.time()))
        string_to_sign = f"{ts_int}\n{secret}"
        hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        body["timestamp"] = ts_int
        body["sign"] = base64.b64encode(hmac_code).decode("utf-8")
    resp = httpx.post(webhook_url, json=body, timeout=8.0)
    resp.raise_for_status()
    data = resp.json()
    err_code = data.get("code") if "code" in data else data.get("StatusCode", 0)
    if err_code != 0:
        err_msg = data.get("msg") or data.get("StatusMessage") or str(data)
        raise RuntimeError(f"[code={err_code}] {err_msg}")


def dispatch_alert_sync(
    alert_code: str,
    severity: str,
    title: str,
    detail: Optional[Dict[str, Any]] = None,
    bypass_cooldown: bool = False,
    target_id: Optional[int] = None,
    db_path: Path = DB_PATH,
) -> List[Dict[str, Any]]:
    """Send alert notifications via Feishu Robot Webhook and audit every dispatch receipt."""
    ensure_notify_tables(db_path)
    sev = severity.upper()
    sev_rank = SEVERITY_RANK.get(sev, 2)
    payload = detail or {}
    global_feishu = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
    global_secret = os.getenv("FEISHU_WEBHOOK_SECRET", "").strip()

    conn = get_connection(db_path)
    try:
        if target_id is not None:
            rows = conn.execute(
                "SELECT id, name, feishu_webhook, feishu_secret, min_severity "
                "FROM alert_feishu_target WHERE is_deleted = 0 AND id = ?",
                (int(target_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, name, feishu_webhook, feishu_secret, min_severity "
                "FROM alert_feishu_target WHERE is_deleted = 0 AND enabled = 1"
            ).fetchall()
        recipients = [dict(r) for r in rows]
    finally:
        conn.close()

    results: List[Dict[str, Any]] = []
    now = time.monotonic()

    def _log(rec_name: str, wh_masked: str, st: str, msg_d: str) -> None:
        with db_cursor(db_path) as cur:
            cur.execute(
                """
                INSERT INTO alert_feishu_log
                (alert_code, severity, title, recipient_name, webhook_masked, channel, status, detail)
                VALUES (?, ?, ?, ?, ?, 'feishu', ?, ?)
                """,
                (alert_code, sev, title, rec_name, wh_masked, st, msg_d),
            )
        results.append(
            {
                "recipient_name": rec_name,
                "webhook_masked": wh_masked,
                "channel": "feishu",
                "status": st,
                "detail": msg_d,
            }
        )

    def _pass_cooldown(wh_key: str) -> bool:
        if bypass_cooldown:
            return True
        ckey = (alert_code, "feishu", wh_key)
        with _cooldown_lock:
            prev = _last_sent.get(ckey)
            if prev is not None and (now - prev) < COOLDOWN_SECONDS:
                return False
            _last_sent[ckey] = now
        return True

    sent_urls = set()
    feishu_targets: List[tuple[str, str, str]] = []
    for rec in recipients:
        if target_id is None and sev_rank < SEVERITY_RANK.get(rec["min_severity"], 2):
            continue
        wh = (rec.get("feishu_webhook") or "").strip()
        sec = (rec.get("feishu_secret") or "").strip()
        if wh and wh not in sent_urls:
            sent_urls.add(wh)
            feishu_targets.append((rec["name"], wh, sec))

    if target_id is None and global_feishu and global_feishu not in sent_urls:
        sent_urls.add(global_feishu)
        feishu_targets.append(("全局飞书风控群 (.env)", global_feishu, global_secret))

    if not feishu_targets:
        if bypass_cooldown:
            _log(
                "未配置飞书目标",
                "(无 Webhook)",
                "DRY_RUN",
                "尚未添加飞书机器人 Webhook（请在左侧粘贴飞书群机器人链接或在 .env 配置 FEISHU_WEBHOOK_URL），已演练记账",
            )
        return results

    for rec_name, wh, sec in feishu_targets:
        if not _pass_cooldown(wh):
            continue
        masked = _mask_webhook(wh)
        if not FEISHU_URL_RE.fullmatch(wh):
            _log(rec_name, masked, "DRY_RUN", "Webhook 格式未通过官方域名校验，已演练记账")
            continue
        try:
            _send_feishu_card(wh, alert_code, sev, title, payload, rec_name, target_secret=sec)
            _log(rec_name, masked, "SENT", "飞书交互式告警卡片推送成功 (HTTP 200)")
        except Exception as exc:
            _log(rec_name, masked, "FAILED", f"飞书推送失败: {str(exc)[:180]}")

    return results


def dispatch_alert_async(
    alert_code: str,
    severity: str,
    title: str,
    detail: Optional[Dict[str, Any]] = None,
    db_path: Path = DB_PATH,
) -> None:
    """Fire-and-forget Feishu webhook dispatch on a daemon thread so real-time streaming never stalls."""
    t = threading.Thread(
        target=dispatch_alert_sync,
        kwargs={"alert_code": alert_code, "severity": severity, "title": title, "detail": detail, "db_path": db_path},
        daemon=True,
    )
    t.start()
