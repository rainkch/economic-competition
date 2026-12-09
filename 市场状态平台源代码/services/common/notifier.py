"""SMTP Email Alert Notification & Dispatch Audit Engine.

- Zero hardcoded credentials: reads SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASSWORD / SMTP_FROM from environment (.env).
- Non-blocking background dispatch so real-time streaming latency (<2ms) is never impacted.
- Built-in 5-minute cooldown per (alert_code, recipient_email) to avoid alert storms.
- Graceful DRY_RUN fallback when SMTP is unconfigured so offline demos and tests succeed cleanly.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import smtplib
import threading
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv

from pipeline.database import DB_PATH, PROJECT_ROOT, db_cursor, get_connection

# Load local .env if present (never overrides already-exported env vars)
_ENV_FILE = PROJECT_ROOT / ".env"
if _ENV_FILE.exists():
    load_dotenv(_ENV_FILE, override=False)

SEVERITY_RANK = {"INFO": 1, "WARNING": 2, "CRITICAL": 3}
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
FEISHU_URL_RE = re.compile(r"^https://open\.(feishu\.cn|larksuite\.com)/open-apis/bot/v2/hook/[A-Za-z0-9\-_]+$")
COOLDOWN_SECONDS = 300.0
_cooldown_lock = threading.Lock()
_last_sent: Dict[tuple, float] = {}


def ensure_notify_tables(db_path: Path = DB_PATH) -> None:
    with db_cursor(db_path) as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_recipient (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                feishu_webhook TEXT NOT NULL DEFAULT '',
                min_severity TEXT NOT NULL DEFAULT 'WARNING',
                enabled INTEGER NOT NULL DEFAULT 1,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        cols = {r[1] for r in cur.execute("PRAGMA table_info(alert_recipient)").fetchall()}
        if "feishu_webhook" not in cols:
            cur.execute("ALTER TABLE alert_recipient ADD COLUMN feishu_webhook TEXT NOT NULL DEFAULT ''")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_dispatch_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alert_code TEXT NOT NULL,
                severity TEXT NOT NULL,
                title TEXT NOT NULL,
                recipient_name TEXT NOT NULL,
                recipient_email TEXT NOT NULL,
                channel TEXT NOT NULL DEFAULT 'email',
                status TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )


def feishu_status() -> Dict[str, Any]:
    url = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
    secret = os.getenv("FEISHU_WEBHOOK_SECRET", "").strip()
    configured = bool(url and FEISHU_URL_RE.fullmatch(url))
    masked = (url[:42] + "..." + url[-6:]) if len(url) > 50 else ("(已配置)" if url else "(未配置 FEISHU_WEBHOOK_URL)")
    return {
        "configured": configured,
        "mode": "FEISHU_LIVE" if configured else "DRY_RUN",
        "webhook_masked": masked,
        "signed": bool(secret),
    }


def smtp_status() -> Dict[str, Any]:
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "465") or "465")
    user = os.getenv("SMTP_USER", "").strip()
    pwd = os.getenv("SMTP_PASSWORD", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip() or user
    use_ssl = os.getenv("SMTP_USE_SSL", "true").strip().lower() in ("1", "true", "yes")
    configured = bool(host and user and pwd)
    masked_user = (user[:2] + "***" + user[user.index("@"):]) if ("@" in user and len(user) > 3) else ("***" if user else "")
    return {
        "configured": configured,
        "mode": "SMTP_LIVE" if configured else "DRY_RUN",
        "host": host or "(未配置 SMTP_HOST)",
        "port": port,
        "user_masked": masked_user,
        "sender": sender,
        "use_ssl": use_ssl,
    }


def list_recipients(db_path: Path = DB_PATH) -> Dict[str, Any]:
    ensure_notify_tables(db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT id, name, email, feishu_webhook, min_severity, enabled, created_at, updated_at "
            "FROM alert_recipient WHERE is_deleted = 0 ORDER BY id DESC"
        ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            wh = d.get("feishu_webhook") or ""
            d["has_feishu"] = bool(wh)
            d["feishu_webhook_masked"] = (wh[:36] + "..." + wh[-6:]) if len(wh) > 45 else wh
            items.append(d)
        return {"smtp": smtp_status(), "feishu": feishu_status(), "items": items}
    finally:
        conn.close()


def upsert_recipient(
    name: str,
    email: str,
    min_severity: str = "WARNING",
    enabled: bool = True,
    feishu_webhook: str = "",
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    ensure_notify_tables(db_path)
    clean_name = name.strip()
    clean_email = email.strip().lower()
    clean_wh = (feishu_webhook or "").strip()
    sev = min_severity.strip().upper()
    if not clean_name:
        raise ValueError("接收人姓名不能为空")
    if not EMAIL_RE.fullmatch(clean_email):
        raise ValueError("邮箱格式不正确")
    if clean_wh and not FEISHU_URL_RE.fullmatch(clean_wh):
        raise ValueError("飞书 Webhook 格式不正确，需以 https://open.feishu.cn/open-apis/bot/v2/hook/ 开头")
    if sev not in SEVERITY_RANK:
        raise ValueError("min_severity 必须为 INFO / WARNING / CRITICAL")
    with db_cursor(db_path) as cur:
        cur.execute(
            """
            INSERT INTO alert_recipient (name, email, feishu_webhook, min_severity, enabled, is_deleted, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, datetime('now'))
            ON CONFLICT(email) DO UPDATE SET
                name = excluded.name,
                feishu_webhook = excluded.feishu_webhook,
                min_severity = excluded.min_severity,
                enabled = excluded.enabled,
                is_deleted = 0,
                updated_at = datetime('now')
            """,
            (clean_name, clean_email, clean_wh, sev, 1 if enabled else 0),
        )
        row = cur.execute(
            "SELECT id, name, email, feishu_webhook, min_severity, enabled, updated_at FROM alert_recipient WHERE email = ?",
            (clean_email,),
        ).fetchone()
    return dict(row)


def soft_delete_recipient(recipient_id: int, db_path: Path = DB_PATH) -> Dict[str, Any]:
    ensure_notify_tables(db_path)
    with db_cursor(db_path) as cur:
        res = cur.execute(
            "UPDATE alert_recipient SET is_deleted = 1, updated_at = datetime('now') WHERE id = ? AND is_deleted = 0",
            (recipient_id,),
        )
        if res.rowcount == 0:
            raise KeyError("接收人不存在")
    return {"status": "deleted", "id": recipient_id}


def list_dispatch_logs(limit: int = 30, db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    ensure_notify_tables(db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT id, alert_code, severity, title, recipient_name, recipient_email, channel, status, detail, created_at "
            "FROM alert_dispatch_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _send_smtp_html(to_email: str, subject: str, html_body: str, text_body: str) -> None:
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "465") or "465")
    user = os.getenv("SMTP_USER", "").strip()
    pwd = os.getenv("SMTP_PASSWORD", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip() or user
    use_ssl = os.getenv("SMTP_USE_SSL", "true").strip().lower() in ("1", "true", "yes")
    use_tls = os.getenv("SMTP_USE_TLS", "false").strip().lower() in ("1", "true", "yes")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if use_ssl or port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=10) as server:
            server.login(user, pwd)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=10) as server:
            server.ehlo()
            if use_tls or port == 587:
                server.starttls()
                server.ehlo()
            server.login(user, pwd)
            server.send_message(msg)


def _format_alert_email(alert_code: str, severity: str, title: str, detail: Dict[str, Any], recipient_name: str) -> tuple[str, str, str]:
    sev_color = {"CRITICAL": "#ef4444", "WARNING": "#f59e0b", "INFO": "#38bdf8"}.get(severity, "#38bdf8")
    ts = detail.get("timestamp") or time.strftime("%Y-%m-%d %H:%M:%S")
    subject = f"[{severity}] 金融市场状态监控预警 · {title}"
    rows_html = "".join(
        f"<tr><td style='padding:6px 10px;border:1px solid #e2e8f0;color:#475569'>{k}</td>"
        f"<td style='padding:6px 10px;border:1px solid #e2e8f0;font-weight:600;color:#0f172a'>{v}</td></tr>"
        for k, v in detail.items()
    )
    html_body = f"""
    <div style="font-family:-apple-system,PingFang SC,Microsoft YaHei,sans-serif;max-width:600px;margin:0 auto;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
      <div style="background:#0f172a;color:#f8fafc;padding:16px 20px">
        <span style="display:inline-block;background:{sev_color};color:#fff;padding:2px 8px;border-radius:4px;font-size:12px;font-weight:700">{severity}</span>
        <h2 style="margin:8px 0 0;font-size:18px">{title}</h2>
      </div>
      <div style="padding:18px 20px;color:#1e293b;font-size:14px;line-height:1.6">
        <p style="margin-top:0">您好 <b>{recipient_name}</b>，分布式金融市场状态监控平台触发了以下预警：</p>
        <table style="width:100%;border-collapse:collapse;font-size:13px;margin:12px 0">
          <tr><td style="padding:6px 10px;border:1px solid #e2e8f0;color:#475569">规则编码</td><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600">{alert_code}</td></tr>
          <tr><td style="padding:6px 10px;border:1px solid #e2e8f0;color:#475569">触发时间</td><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600">{ts}</td></tr>
          {rows_html}
        </table>
        <p style="font-size:12px;color:#64748b;margin-bottom:0">此邮件由 Market Regime Intelligence Platform 自动发送，请登录监控终端查看详情与处置。</p>
      </div>
    </div>
    """
    text_body = f"[{severity}] {title}\n规则编码: {alert_code}\n触发时间: {ts}\n详情: {detail}\n"
    return subject, html_body, text_body


def _send_feishu_card(webhook_url: str, alert_code: str, severity: str, title: str, detail: Dict[str, Any], recipient_name: str) -> None:
    template = {"CRITICAL": "red", "WARNING": "orange", "INFO": "blue"}.get(severity, "blue")
    ts_str = detail.get("timestamp") or time.strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"**接收人**：{recipient_name}",
        f"**规则编码**：`{alert_code}`",
        f"**触发时间**：{ts_str}",
    ] + [f"**{k}**：{v}" for k, v in detail.items()]
    body: Dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": f"[{severity}] 金融市场状态预警 · {title}"},
                "template": template,
            },
            "elements": [
                {"tag": "markdown", "content": "\n".join(lines)},
                {"tag": "note", "elements": [{"tag": "plain_text", "content": "Market Regime Intelligence Platform · 自动预警推送"}]},
            ],
        },
    }
    secret = os.getenv("FEISHU_WEBHOOK_SECRET", "").strip()
    if secret:
        ts_int = str(int(time.time()))
        string_to_sign = f"{ts_int}\n{secret}"
        hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        body["timestamp"] = ts_int
        body["sign"] = base64.b64encode(hmac_code).decode("utf-8")
    resp = httpx.post(webhook_url, json=body, timeout=8.0)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code", 0) != 0 and data.get("StatusCode", 0) != 0:
        raise RuntimeError(data.get("msg") or data.get("StatusMessage") or str(data))


def dispatch_alert_sync(
    alert_code: str,
    severity: str,
    title: str,
    detail: Optional[Dict[str, Any]] = None,
    bypass_cooldown: bool = False,
    target_email: Optional[str] = None,
    channel: str = "all",
    db_path: Path = DB_PATH,
) -> List[Dict[str, Any]]:
    """Send alert notifications via Email (SMTP) and/or Feishu Webhook, recording every dispatch."""
    ensure_notify_tables(db_path)
    sev = severity.upper()
    sev_rank = SEVERITY_RANK.get(sev, 2)
    payload = detail or {}
    cfg = smtp_status()
    global_feishu = os.getenv("FEISHU_WEBHOOK_URL", "").strip()

    conn = get_connection(db_path)
    try:
        if target_email:
            rows = conn.execute(
                "SELECT id, name, email, feishu_webhook, min_severity FROM alert_recipient WHERE is_deleted = 0 AND email = ?",
                (target_email.strip().lower(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, name, email, feishu_webhook, min_severity FROM alert_recipient WHERE is_deleted = 0 AND enabled = 1"
            ).fetchall()
        recipients = [dict(r) for r in rows]
    finally:
        conn.close()

    results: List[Dict[str, Any]] = []
    now = time.monotonic()

    def _log(rec_name: str, rec_target: str, ch: str, st: str, msg_d: str) -> None:
        with db_cursor(db_path) as cur:
            cur.execute(
                """
                INSERT INTO alert_dispatch_log
                (alert_code, severity, title, recipient_name, recipient_email, channel, status, detail)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (alert_code, sev, title, rec_name, rec_target, ch, st, msg_d),
            )
        results.append(
            {"recipient_name": rec_name, "recipient_email": rec_target, "channel": ch, "status": st, "detail": msg_d}
        )

    def _pass_cooldown(ch: str, target: str) -> bool:
        if bypass_cooldown:
            return True
        ckey = (alert_code, ch, target)
        with _cooldown_lock:
            prev = _last_sent.get(ckey)
            if prev is not None and (now - prev) < COOLDOWN_SECONDS:
                return False
            _last_sent[ckey] = now
        return True

    # 1. Email channel
    if channel in ("all", "email"):
        for rec in recipients:
            if not target_email and sev_rank < SEVERITY_RANK.get(rec["min_severity"], 2):
                continue
            if not _pass_cooldown("email", rec["email"]):
                continue
            subject, html_body, text_body = _format_alert_email(alert_code, sev, title, payload, rec["name"])
            if not cfg["configured"]:
                _log(rec["name"], rec["email"], "email", "DRY_RUN", "未配置 SMTP 环境变量（SMTP_HOST/USER/PASSWORD），已演练记账")
            else:
                try:
                    _send_smtp_html(rec["email"], subject, html_body, text_body)
                    _log(rec["name"], rec["email"], "email", "SENT", f"已通过 {cfg['host']}:{cfg['port']} 发送成功")
                except Exception as exc:
                    _log(rec["name"], rec["email"], "email", "FAILED", f"SMTP 发送失败: {str(exc)[:180]}")

    # 2. Feishu Webhook channel (per-recipient webhook or global FEISHU_WEBHOOK_URL)
    if channel in ("all", "feishu"):
        sent_urls = set()
        feishu_targets: List[tuple[str, str, str]] = []
        for rec in recipients:
            if not target_email and sev_rank < SEVERITY_RANK.get(rec["min_severity"], 2):
                continue
            wh = (rec.get("feishu_webhook") or "").strip() or global_feishu
            if wh and wh not in sent_urls:
                sent_urls.add(wh)
                feishu_targets.append((rec["name"], rec["email"], wh))
        if not feishu_targets and (global_feishu or channel == "feishu"):
            feishu_targets.append(("飞书风控群", "feishu-bot", global_feishu))
        for rec_name, rec_id, wh in feishu_targets:
            if not _pass_cooldown("feishu", wh or rec_id):
                continue
            if not wh or not FEISHU_URL_RE.fullmatch(wh):
                _log(rec_name, rec_id, "feishu", "DRY_RUN", "未配置飞书机器人 Webhook（FEISHU_WEBHOOK_URL 或接收人 Webhook），已演练记账")
            else:
                try:
                    _send_feishu_card(wh, alert_code, sev, title, payload, rec_name)
                    _log(rec_name, rec_id, "feishu", "SENT", "飞书告警卡片推送成功")
                except Exception as exc:
                    _log(rec_name, rec_id, "feishu", "FAILED", f"飞书推送失败: {str(exc)[:180]}")

    return results


def dispatch_alert_async(
    alert_code: str,
    severity: str,
    title: str,
    detail: Optional[Dict[str, Any]] = None,
    db_path: Path = DB_PATH,
) -> None:
    """Fire-and-forget email dispatch on a daemon thread so real-time streaming never stalls."""
    t = threading.Thread(
        target=dispatch_alert_sync,
        kwargs={"alert_code": alert_code, "severity": severity, "title": title, "detail": detail, "db_path": db_path},
        daemon=True,
    )
    t.start()
