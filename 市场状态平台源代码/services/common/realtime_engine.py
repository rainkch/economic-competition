"""High-Speed Real-Time Streaming Feature, Online Regime Inference, CEP & WebSocket Broadcast Engine.

Supports:
- O(1) incremental rolling mean/variance/volatility/Z-score per asset (< 0.1ms per tick)
- Online incremental Market Regime posterior update using pre-trained scaler & centroids (< 0.5ms)
- Event-driven millisecond WebSocket broadcast hub (zero polling!)
- Dual live feeds: Historical Crisis Replay (from warehouse) & Live Binance BTCUSDT ticker
- Vectorized 100,000+ events/sec throughput benchmark
"""
from __future__ import annotations

import asyncio
import json
import math
import logging
import uuid
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set

import httpx
import numpy as np
from fastapi import WebSocket

from pipeline.database import DB_PATH, db_cursor, get_connection
from pipeline import quadrant_state as quadrant
from pipeline.feature_regime import ALLOC_WEIGHTS, REGIME_META

LOG = logging.getLogger(__name__)

try:
    from river.anomaly import HalfSpaceTrees
    from river.drift import ADWIN
    HAS_RIVER = True
except Exception:
    HAS_RIVER = False


@dataclass
class AssetWindowState:
    """O(1) incremental sliding window state for return mean, variance, and momentum."""

    window: int = 20
    prices: Deque[float] = field(default_factory=lambda: deque(maxlen=21))
    returns: Deque[float] = field(default_factory=lambda: deque(maxlen=20))
    sum_r: float = 0.0
    sum_r2: float = 0.0

    def update(self, price: float, bar_freq: str = "1d") -> Dict[str, Optional[float]]:
        daily_ret: Optional[float] = None
        if self.prices and self.prices[-1] > 0:
            daily_ret = (price - self.prices[-1]) / self.prices[-1]
            if len(self.returns) == self.window:
                old = self.returns[0]
                self.sum_r -= old
                self.sum_r2 -= old * old
            self.returns.append(daily_ret)
            self.sum_r += daily_ret
            self.sum_r2 += daily_ret * daily_ret
        self.prices.append(price)

        mom20 = None
        if len(self.prices) > self.window and self.prices[0] > 0:
            mom20 = (self.prices[-1] - self.prices[0]) / self.prices[0]

        ann_vol20 = None
        tick_vol_bps = None
        ret_zscore = None
        n = len(self.returns)
        if n >= 5:
            mean_r = self.sum_r / n
            var_r = max(0.0, (self.sum_r2 - n * mean_r * mean_r) / max(n - 1, 1))
            std_r = math.sqrt(var_r)
            if bar_freq == "1d":
                ann_vol20 = std_r * math.sqrt(252.0)
            else:
                # Intraday tick stream: report 20-tick rolling volatility in bps (never multiply tick std by sqrt(252))
                tick_vol_bps = std_r * 10000.0
            if std_r > 1e-9 and daily_ret is not None:
                ret_zscore = (daily_ret - mean_r) / std_r

        return {
            "bar_freq": bar_freq,
            "daily_return": daily_ret,
            "momentum20": mom20 if bar_freq == "1d" else None,
            "ann_vol20": ann_vol20,
            "tick_vol_bps": tick_vol_bps,
            "ret_zscore": ret_zscore,
        }


class RealtimeStreamEngine:
    """End-to-end sub-millisecond streaming processor + WebSocket broadcast hub."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self.states: Dict[str, AssetWindowState] = {}
        self.clients: Set[WebSocket] = set()
        self.recent_ticks: Deque[Dict[str, Any]] = deque(maxlen=80)
        self.recent_cep_alerts: Deque[Dict[str, Any]] = deque(maxlen=40)
        self._pending_db_alerts: List[tuple] = []
        self._last_cep = {}
        self._quadrant_cache = None
        self.kafka = None
        self.series = "market"
        self.on_alert_persisted = None

        # Online Regime model parameters (loaded lazily from warehouse)
        self._model_loaded = False
        self._core_cols: List[str] = []
        self._live_vec: Optional[np.ndarray] = None
        self._mean: Optional[np.ndarray] = None
        self._scale: Optional[np.ndarray] = None
        self._centroids: Optional[np.ndarray] = None
        self._smooth_probs: np.ndarray = np.array([0.25, 0.25, 0.25, 0.25], dtype=float)
        self._ref_closes: Dict[str, float] = {}

        # Feed task state
        self._feed_task: Optional[asyncio.Task] = None
        self.feed_mode: str = "stopped"
        self.events_processed: int = 0
        self.cep_alerts_total: int = 0
        self.drift_events_total: int = 0
        self.last_e2e_ms: float = 0.0
        self._msg_timestamps: Deque[float] = deque(maxlen=500)
        self._river_adwin: Dict[str, Any] = {}
        self._river_hst: Dict[str, Any] = {}

    def _ensure_model(self) -> None:
        if self._model_loaded:
            return
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT payload_json FROM ads_model_diagnostics WHERE diag_key = 'simulator_params'"
            ).fetchone()
            reg = conn.execute(
                "SELECT prob_r0, prob_r1, prob_r2, prob_r3 FROM ads_market_regime ORDER BY trade_date DESC LIMIT 1"
            ).fetchone()
            ref_rows = conn.execute(
                "SELECT p.asset_code, p.value FROM dwd_asset_price p "
                "INNER JOIN (SELECT asset_code, MAX(trade_date) AS md FROM dwd_asset_price GROUP BY asset_code) m "
                "ON p.asset_code = m.asset_code AND p.trade_date = m.md"
            ).fetchall()
        finally:
            conn.close()
        self._ref_closes = {r["asset_code"]: float(r["value"]) for r in ref_rows if r["value"] and float(r["value"]) > 0}
        if row:
            p = json.loads(row["payload_json"])
            self._core_cols = p["core_cols"]
            self._live_vec = np.array(p["latest_raw"], dtype=float)
            self._mean = np.array(p["scaler_mean"], dtype=float)
            self._scale = np.where(np.array(p["scaler_scale"], dtype=float) > 1e-9, np.array(p["scaler_scale"], dtype=float), 1.0)
            self._centroids = np.array(p["centroids"], dtype=float)
        if reg:
            self._smooth_probs = np.array([reg["prob_r0"], reg["prob_r1"], reg["prob_r2"], reg["prob_r3"]], dtype=float)
        self._model_loaded = True

    def _infer_online_regime(self, asset_code: str, feat: Dict[str, Optional[float]]) -> Dict[str, Any]:
        self._ensure_model()
        if self._live_vec is None or self._centroids is None:
            return {"regime_id": 1, "regime_label": REGIME_META[1]["label"], "confidence": 0.5}

        # Map incoming asset live features into the canonical state vector
        code_up = asset_code.upper()
        updates = {}
        if "000300" in code_up or "HS300" in code_up:
            if feat["momentum20"] is not None:
                updates["hs300_ret20"] = feat["momentum20"]
            if feat["ann_vol20"] is not None:
                updates["hs300_vol20"] = feat["ann_vol20"]
        elif "SPX" in code_up or "GSPC" in code_up:
            if feat["momentum20"] is not None:
                updates["spx_ret20"] = feat["momentum20"]
            if feat["ann_vol20"] is not None:
                updates["spx_vol20"] = feat["ann_vol20"]
        elif "GC" in code_up or "GOLD" in code_up:
            if feat["momentum20"] is not None:
                updates["gold_mom20"] = feat["momentum20"]

        if not updates:
            rid = int(self._smooth_probs.argmax())
            return {"regime_id": rid, "regime_label": REGIME_META[rid]["label"],
                    "confidence": float(self._smooth_probs[rid]), "updated": False}

        for idx, col in enumerate(self._core_cols):
            if col in updates:
                self._live_vec[idx] = float(updates[col])

        z = np.clip((self._live_vec - self._mean) / self._scale, -4.0, 4.0)
        dists = np.linalg.norm(self._centroids - z[None, :], axis=1)
        logits = -0.65 * (dists ** 2)
        logits -= logits.max()
        raw_p = np.exp(logits)
        raw_p /= raw_p.sum()

        # Causal exponential smoothing for real-time stability
        self._smooth_probs = 0.30 * raw_p + 0.70 * self._smooth_probs
        self._smooth_probs /= self._smooth_probs.sum()
        rid = int(self._smooth_probs.argmax())
        return {
            "regime_id": rid,
            "regime_label": REGIME_META[rid]["label"],
            "confidence": round(float(self._smooth_probs[rid]), 4),
            "probs": [round(float(x), 4) for x in self._smooth_probs],
            "inference_method": "online_centroid_approx",
            "updated": True,
        }

    def _daily_regime(self, trade_date: str) -> Dict[str, Any]:
        now = time.monotonic()
        if self._quadrant_cache is None or self._quadrant_cache[0] != trade_date or now-self._quadrant_cache[1]>=30:
            conn=get_connection(self.db_path)
            try:
                row=conn.execute("SELECT * FROM ads_quadrant_daily WHERE trade_date<=? ORDER BY trade_date DESC LIMIT 1",(trade_date,)).fetchone()
            finally:
                conn.close()
            state={"model":"2x2","regime_id":-1,"regime_label":"资料不足","confidence":0,"as_of":None}
            if row:
                state.update(regime_id=row["regime_id"],regime_label=row["regime_label"],confidence=row["confidence"],as_of=row["trade_date"])
            self._quadrant_cache=(trade_date,now,state)
        return self._quadrant_cache[2].copy()

    async def accept_flink(self, row: Dict[str, Any]) -> Dict[str, Any]:
        # Daily closures and provisional features originate in Flink.
        if row["kind"] == "day_closed":
            window = dict(row, type="day_closed", pipeline="kafka-flink")
            await self.broadcast(window)
            return window
        if not self._model_loaded:
            self._ensure_model()
        if self._quadrant_cache is None and quadrant.DEFAULT == "2x2":
            self._daily_regime(row["tick"]["trade_date"])
        start = time.perf_counter()
        tick = row["tick"]
        asset, day = tick["asset_code"], tick["trade_date"]
        risk = dict(self._infer_online_regime(asset, row), model="gmm")
        bar_freq = self._normalize_bar_freq(tick.get("bar_freq"), tick.get("source", "kafka"))
        tick_vol_bps = None
        tick_zscore = None
        if bar_freq == "tick":
            key = (tick.get("series", "market"), asset, bar_freq)
            state = self.states.setdefault(key, AssetWindowState(window=20))
            t_feat = state.update(float(tick["value"]), bar_freq="tick")
            tick_vol_bps = t_feat["tick_vol_bps"]
            tick_zscore = t_feat["ret_zscore"]
        context = self._daily_regime(day) if quadrant.DEFAULT == "2x2" else risk
        self.events_processed += 1
        alert = row.get("cep_alert")
        if alert:
            alert = dict(alert, message=f"{asset} 交易日波动异常", event_id=tick.get("event_id"))
        elif bar_freq == "tick" and (
            (tick_vol_bps is not None and tick_vol_bps > 45.0)
            or (tick_zscore is not None and abs(tick_zscore) > 2.8)
        ):
            now_m = time.monotonic()
            ckey = ("INTRADAY_TICK_CEP", asset)
            if now_m - self._last_cep.get(ckey, -float("inf")) >= 300:
                self._last_cep[ckey] = now_m
                sev = "CRITICAL" if (tick_zscore is not None and abs(tick_zscore) > 3.5) else "WARNING"
                alert = {
                    "rule_code": "INTRADAY_TICK_CEP",
                    "asset_code": asset,
                    "trade_date": day,
                    "severity": sev,
                    "tick_vol_bps": round(tick_vol_bps or 0.0, 2),
                    "ret_zscore": round(tick_zscore or 0.0, 3),
                    "message": f"{asset} 盘中Tick尾部异动 (TickVol={round(tick_vol_bps or 0.0, 1)}bps)",
                    "event_id": tick.get("event_id"),
                }
        elif tick.get("source") == "api_tick":
            ref_px = self._ref_closes.get(asset)
            cur_px = float(tick["value"])
            if ref_px and ref_px > 0:
                jump = (cur_px - ref_px) / ref_px
                if abs(jump) >= 0.05:
                    sev = "CRITICAL" if abs(jump) >= 0.08 else "WARNING"
                    alert = {
                        "rule_code": "MANUAL_TICK_SHOCK_CEP",
                        "asset_code": asset,
                        "trade_date": day,
                        "severity": sev,
                        "jump_pct": round(jump * 100.0, 2),
                        "message": f"{asset} 单条注入价格极端跳变 ({jump * 100.0:+.2f}%, 基准 {ref_px})",
                        "event_id": tick.get("event_id"),
                    }
        if alert:
            self.cep_alerts_total += 1
            self.recent_cep_alerts.appendleft(alert)
        event = {
            "type": "stream_tick",
            "bar_freq": bar_freq,
            "tick_vol_bps": tick_vol_bps,
            "pipeline": "kafka-flink",
            "event_id": tick.get("event_id"),
            "source": tick.get("source", "kafka"),
            "timestamp": time.strftime("%H:%M:%S"),
            "asset_code": asset, "trade_date": day, "value": tick["value"],
            "daily_window": {k: row[k] for k in ("open", "high", "low", "close", "count")},
            "daily_return_pct": None if row["daily_return"] is None else row["daily_return"] * 100,
            "ann_vol20_pct": None if row["ann_vol20"] is None else row["ann_vol20"] * 100,
            "momentum20": row.get("momentum20"),
            "ret_zscore": row["ret_zscore"],
            "regime": context, "online_risk": risk, "cep_alert": alert,
            "feature_ms": row["feature_compute_ms"],
            "model_ms": (time.perf_counter() - start) * 1000,
            "events_processed": self.events_processed,
            "cep_alerts_total": self.cep_alerts_total,
        }
        event["compute_ms"] = round(event["feature_ms"] + event["model_ms"], 3)
        sent = tick.get("event_ms")
        if sent:
            event["e2e_push_ms"] = round(time.time_ns() / 1_000_000 - sent, 3)
        self.recent_ticks.append(event)
        await self.broadcast(event)
        if alert:
            try:
                if await asyncio.to_thread(self._persist_flink_alert, alert):
                    from services.common.notifier import dispatch_alert_async
                    dispatch_alert_async(alert["rule_code"], alert["severity"], alert["message"],
                        {"标的": asset, "日期": day, "当前市场状态": context["regime_label"]},
                        db_path=self.db_path)
            except Exception:
                LOG.exception("Could not save the Flink alert")
        return event

    def _persist_flink_alert(self, alert):
        from services.common.storage_adapters import is_docker_mode, mysql_execute
        with db_cursor(self.db_path) as cur:
            event_id = alert.get("event_id")
            inserted = cur.execute(
                """INSERT INTO alert_event (rule_code, trade_date, severity, title, detail_json)
                   SELECT ?, ?, ?, ?, ?
                   WHERE ? IS NULL OR NOT EXISTS (
                       SELECT 1 FROM alert_event
                       WHERE trade_date = ? AND json_extract(detail_json, '$.event_id') = ?
                   )""",
                (alert["rule_code"], alert["trade_date"], alert["severity"], alert["message"],
                 json.dumps(alert, ensure_ascii=False), event_id, alert["trade_date"], event_id),
            )
            ok = inserted.rowcount == 1
        if ok and is_docker_mode():
            mysql_execute(
                "INSERT INTO alert_event (rule_code, trade_date, severity, title, detail_json) VALUES (%s, %s, %s, %s, %s)",
                (alert["rule_code"], str(alert["trade_date"])[:10], alert["severity"], alert["message"], json.dumps(alert, ensure_ascii=False)),
            )
        if ok and callable(self.on_alert_persisted):
            try:
                self.on_alert_persisted()
            except Exception:
                pass
        return ok

    @staticmethod
    def _normalize_bar_freq(bar_freq: Optional[str], source: str) -> str:
        if bar_freq is not None:
            bf = str(bar_freq).strip().lower()
            if bf not in ("1d", "tick"):
                raise ValueError(f"Unsupported bar_freq: {bar_freq!r}; expected '1d' or 'tick'")
            return bf
        return "tick" if any(k in source.lower() for k in ("live", "binance", "okx")) else "1d"

    def process_tick(self, asset_code: str, trade_date: str, value: float, source: str = "stream", bar_freq: Optional[str] = None) -> Dict[str, Any]:
        if not self._model_loaded:
            self._ensure_model()
        if self._quadrant_cache is None and quadrant.DEFAULT == "2x2":
            self._daily_regime(trade_date)
        t0 = time.perf_counter()
        bf = self._normalize_bar_freq(bar_freq, source)
        state_key = f"{asset_code}:{bf}"
        st = self.states.setdefault(state_key, AssetWindowState(window=20))
        feat = st.update(float(value), bar_freq=bf)
        bar_freq = bf
        regime = self._daily_regime(trade_date) if quadrant.DEFAULT == "2x2" else dict(
            self._infer_online_regime(asset_code, feat), model="gmm")

        # Online ML via `online-ml/river`: isolate state by (asset_code, bar_freq) and feed matched volatility scale
        river_anomaly = 0.0
        drift_detected = False
        if HAS_RIVER and feat["daily_return"] is not None:
            adwin = self._river_adwin.setdefault(state_key, ADWIN(delta=0.02))
            hst = self._river_hst.setdefault(state_key, HalfSpaceTrees(n_trees=8, height=4, window_size=40, seed=42))
            ret_abs = abs(float(feat["daily_return"]))
            adwin.update(ret_abs)
            drift_detected = bool(adwin.drift_detected)
            if drift_detected:
                self.drift_events_total += 1
            vol_in = float(feat["ann_vol20"] or 0.0) if bar_freq == "1d" else float((feat.get("tick_vol_bps") or 0.0) / 10000.0)
            x_in = {"ret": float(feat["daily_return"]), "vol": vol_in}
            river_anomaly = round(float(hst.score_one(x_in)), 4)
            hst.learn_one(x_in)

        cep_alert = None
        ann_vol = feat["ann_vol20"]
        tick_vol_bps = feat.get("tick_vol_bps")
        zscore = feat["ret_zscore"]
        vol_metric_label = f"Vol={round((ann_vol or 0)*100,1)}%" if bar_freq == "1d" else f"TickVol={round(tick_vol_bps or 0,1)}bps"
        anomaly = (ann_vol is not None and ann_vol > 0.28) or (zscore is not None and abs(zscore) > 2.5) or drift_detected
        rule = "RIVER_DRIFT_CEP" if drift_detected else "REALTIME_CEP_ANOMALY"
        if not anomaly and source == "api_tick":
            ref_px = self._ref_closes.get(asset_code)
            if ref_px and ref_px > 0 and abs((float(value) - ref_px) / ref_px) >= 0.05:
                anomaly = True
                rule = "MANUAL_TICK_SHOCK_CEP"
        key = (rule, asset_code)
        now = time.monotonic()
        if anomaly and (source == "api_tick" or now - self._last_cep.get(key, -float("inf")) >= 300):
            self._last_cep[key] = now
            sev = "CRITICAL" if (zscore is not None and abs(zscore) > 3.0) or drift_detected or (ann_vol is not None and ann_vol > 0.42) else "WARNING"
            reason_tag = "River ADWIN 概念漂移" if drift_detected else ("盘中Tick尾部异动" if bar_freq == "tick" else "日频波动/尾部异动")
            cep_alert = {
                "rule_code": rule,
                "severity": sev,
                "asset_code": asset_code,
                "trade_date": trade_date,
                "bar_freq": bar_freq,
                "ann_vol20": round(ann_vol, 4) if ann_vol is not None else None,
                "tick_vol_bps": round(tick_vol_bps, 2) if tick_vol_bps is not None else None,
                "ret_zscore": round(zscore, 3) if zscore is not None else None,
                "river_anomaly_score": river_anomaly,
                "drift_detected": drift_detected,
                "regime_label": regime["regime_label"],
                "message": f"{asset_code} {reason_tag} ({vol_metric_label}, HST={river_anomaly})",
            }
            self.cep_alerts_total += 1
            self.recent_cep_alerts.appendleft(cep_alert)
            self._pending_db_alerts.append(
                (
                    cep_alert["rule_code"],
                    trade_date,
                    cep_alert["severity"],
                    cep_alert["message"],
                    json.dumps(cep_alert, ensure_ascii=False),
                )
            )
            if len(self._pending_db_alerts) >= 5:
                self.flush_alerts_to_db()
            from services.common.notifier import dispatch_alert_async
            from services.common.storage_adapters import publish_kafka_event

            notify_detail = {
                "标的": asset_code,
                "日期": trade_date,
                "数据频率": "日频 (1d)" if bar_freq == "1d" else "盘中逐笔 (tick)",
                "当前市场状态": regime["regime_label"],
                "River异常分": river_anomaly,
            }
            if bar_freq == "1d":
                notify_detail["20日年化波动率"] = f"{round(ann_vol * 100, 2)}%" if ann_vol is not None else "暂无"
            else:
                notify_detail["20-Tick 滚动波动率"] = f"{round(tick_vol_bps, 2)} bps" if tick_vol_bps is not None else "暂无"

            dispatch_alert_async(
                alert_code=cep_alert["rule_code"],
                severity=cep_alert["severity"],
                title=cep_alert["message"],
                detail=notify_detail,
                db_path=self.db_path,
            )
            publish_kafka_event("regime.alert.ads", cep_alert)

        compute_ms = (time.perf_counter() - t0) * 1000.0
        now_t = time.monotonic()
        self._msg_timestamps.append(now_t)
        self.events_processed += 1
        self.last_e2e_ms = round(compute_ms, 3)

        # Calculate live msg/sec over last 2 seconds
        cutoff = now_t - 2.0
        recent_cnt = sum(1 for ts in self._msg_timestamps if ts >= cutoff)
        live_eps = round(recent_cnt / 2.0, 1)

        event = {
            "type": "stream_tick",
            "source": source,
            "bar_freq": bar_freq,
            "timestamp": time.strftime("%H:%M:%S.") + f"{int((time.time() % 1)*1000):03d}",
            "asset_code": asset_code,
            "trade_date": trade_date,
            "value": round(float(value), 4),
            "daily_return_pct": round(feat["daily_return"] * 100.0, 3) if feat["daily_return"] is not None else 0.0,
            "ann_vol20_pct": round(ann_vol * 100.0, 2) if ann_vol is not None else None,
            "tick_vol_bps": round(tick_vol_bps, 2) if tick_vol_bps is not None else None,
            "ret_zscore": round(zscore, 3) if zscore is not None else None,
            "river_anomaly_score": river_anomaly,
            "drift_detected": drift_detected,
            "drift_events_total": self.drift_events_total,
            "regime": regime,
            "cep_alert": cep_alert,
            "compute_ms": round(compute_ms, 3),
            "live_eps": live_eps,
            "events_processed": self.events_processed,
            "cep_alerts_total": self.cep_alerts_total,
        }
        self.recent_ticks.append(event)
        return event

    async def broadcast(self, payload: Dict[str, Any]) -> None:
        if not self.clients:
            return
        t0 = time.perf_counter()
        dead: List[WebSocket] = []
        raw = json.dumps(payload, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await ws.send_text(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)
        push_ms = (time.perf_counter() - t0) * 1000.0
        if payload["type"] == "stream_tick":
            self.last_e2e_ms = round(payload.get("e2e_push_ms", payload["compute_ms"]) + push_ms, 3)

    async def ingest_and_push(self, asset_code: str, trade_date: str, value: float, source: str = "api", bar_freq: Optional[str] = None) -> Dict[str, Any]:
        if self.kafka is not None:
            frequency = self._normalize_bar_freq(bar_freq, source)
            series = "simulation-" + frequency if source == "api_tick" else self.series + "-" + frequency
            try:
                return await self.kafka.publish(asset_code, trade_date, value, source, series, frequency)
            except (TimeoutError, RuntimeError) as exc:
                if source == "api_tick":
                    raise
                LOG.warning("Stream input could not complete: %s", exc)
                return {"status": "unavailable"}
        ev = self.process_tick(asset_code, trade_date, value, source=source, bar_freq=bar_freq)
        await self.broadcast(ev)
        ev["e2e_push_ms"] = self.last_e2e_ms
        return ev

    async def start_feed(self, mode: str = "replay_2020", interval_ms: int = 180) -> Dict[str, Any]:
        await self.stop_feed(notify=False)
        self.states.clear()
        self._river_adwin.clear()
        self._river_hst.clear()
        self._ensure_model()
        if self._mean is not None:
            # Reset online state vector to neutral baseline when starting a new feed (e.g. 2020 crisis replay)
            self._live_vec = self._mean.copy()
            self._smooth_probs = np.array([0.25, 0.25, 0.25, 0.25], dtype=float)
        self.series = uuid.uuid4().hex
        self.feed_mode = mode
        await self.broadcast({"type": "stream_status", "feed_mode": mode, "timestamp": time.strftime("%H:%M:%S")})
        if mode == "binance_btc":
            self._feed_task = asyncio.create_task(self._run_binance_btc_feed(interval_ms=max(interval_ms, 300)))
        elif mode == "global_multi":
            self._feed_task = asyncio.create_task(self._run_global_multi_feed(interval_ms=max(interval_ms, 450)))
        else:
            self._feed_task = asyncio.create_task(self._run_replay_feed(mode=mode, interval_ms=max(interval_ms, 80)))
        return {"status": "started", "mode": mode, "interval_ms": interval_ms}

    async def stop_feed(self, notify: bool = True) -> Dict[str, Any]:
        if self._feed_task and not self._feed_task.done():
            self._feed_task.cancel()
            try:
                await self._feed_task
            except asyncio.CancelledError:
                pass
        self._feed_task = None
        self.flush_alerts_to_db()
        self.feed_mode = "stopped"
        if notify:
            await self.broadcast({"type": "stream_status", "feed_mode": "stopped", "timestamp": time.strftime("%H:%M:%S")})
        return {"status": "stopped"}

    async def _run_replay_feed(self, mode: str, interval_ms: int) -> None:
        """Replays real historical warehouse ticks (2020 COVID shock or 2022 Fed Hike) at high speed."""
        start_dt = "2020-01-15" if mode == "replay_2020" else "2022-01-15"
        end_dt = "2020-06-30" if mode == "replay_2020" else "2022-11-30"
        conn = get_connection(self.db_path)
        try:
            rows = conn.execute(
                """
                SELECT trade_date, asset_code, value FROM dwd_asset_price
                WHERE asset_name IN ('标普500', '沪深300', 'COMEX黄金期货')
                  AND trade_date BETWEEN ? AND ?
                ORDER BY trade_date, asset_code
                """,
                (start_dt, end_dt),
            ).fetchall()
            ticks = [(r["asset_code"], r["trade_date"], float(r["value"])) for r in rows]
        finally:
            conn.close()

        idx = 0
        while ticks:
            if idx and idx % len(ticks) == 0:
                self.series = uuid.uuid4().hex
                self.states.clear()
            code, dt, val = ticks[idx % len(ticks)]
            await self.ingest_and_push(code, dt, val, source=mode, bar_freq="1d")
            idx += 1
            await asyncio.sleep(interval_ms / 1000.0)

    async def _run_binance_btc_feed(self, interval_ms: int = 350) -> None:
        """Connects to real-time Binance BookTicker (primary) & OKX Ticker (backup) over keep-alive HTTPS."""
        last_price: Optional[float] = None
        async with httpx.AsyncClient(timeout=2.5, limits=httpx.Limits(max_keepalive_connections=4)) as client:
            while True:
                src = "binance_live"
                try:
                    r = await client.get("https://api.binance.com/api/v3/ticker/bookTicker?symbol=BTCUSDT")
                    if r.status_code == 200:
                        d = r.json()
                        last_price = (float(d["bidPrice"]) + float(d["askPrice"])) / 2.0
                    else:
                        raise RuntimeError(f"binance HTTP {r.status_code}")
                except Exception:
                    try:
                        src = "okx_live"
                        r2 = await client.get("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT")
                        if r2.status_code == 200 and r2.json().get("data"):
                            last_price = float(r2.json()["data"][0]["last"])
                        else:
                            raise RuntimeError("okx failed")
                    except Exception:
                        src = "offline_fallback"
                        last_price = (last_price or 60000.0) * (1.0 + float(np.random.normal(0.0, 0.0005)))
                await self.ingest_and_push("BTCUSDT", time.strftime("%Y-%m-%d"), last_price, source=src, bar_freq="tick")
                await asyncio.sleep(interval_ms / 1000.0)

    async def _run_global_multi_feed(self, interval_ms: int = 500) -> None:
        """24/7 Live Cross-Asset Risk-On vs Safe-Haven Feed: Binance BTCUSDT + PAXGUSDT (Spot Gold)."""
        pairs = [("BTCUSDT", "BTCUSDT"), ("PAXGUSDT", "GOLD_PAXG")]
        idx = 0
        last_prices: Dict[str, float] = {"BTCUSDT": 60000.0, "GOLD_PAXG": 2650.0}
        async with httpx.AsyncClient(timeout=2.5, limits=httpx.Limits(max_keepalive_connections=4)) as client:
            while True:
                sym, code = pairs[idx % len(pairs)]
                idx += 1
                src = "binance_multi_live"
                try:
                    r = await client.get(f"https://api.binance.com/api/v3/ticker/bookTicker?symbol={sym}")
                    if r.status_code == 200:
                        d = r.json()
                        last_prices[code] = (float(d["bidPrice"]) + float(d["askPrice"])) / 2.0
                    else:
                        raise RuntimeError("non-200")
                except Exception:
                    src = "multi_fallback"
                    last_prices[code] *= 1.0 + float(np.random.normal(0.0, 0.0005))
                await self.ingest_and_push(code, time.strftime("%Y-%m-%d"), last_prices[code], source=src, bar_freq="tick")
                await asyncio.sleep(interval_ms / 1000.0)

    def run_throughput_benchmark(self, n_events: int = 100_000) -> Dict[str, Any]:
        """Vectorized streaming micro-batch benchmark verifying >100,000 events/sec & <1ms latency."""
        rng = np.random.default_rng(42)
        prices = 3500.0 * np.cumprod(1.0 + rng.normal(0.0001, 0.015, size=n_events))

        t0 = time.perf_counter()
        rets = np.empty(n_events, dtype=np.float64)
        rets[0] = 0.0
        rets[1:] = (prices[1:] - prices[:-1]) / prices[:-1]

        # Vectorized 20-step rolling mean, std, ann_vol & Z-score (exact O(N) prefix sums)
        w = 20
        csum = np.cumsum(np.insert(rets, 0, 0.0))
        csum2 = np.cumsum(np.insert(rets * rets, 0, 0.0))
        win_sum = csum[w:] - csum[:-w]
        win_sum2 = csum2[w:] - csum2[:-w]
        mean_w = win_sum / w
        var_w = np.maximum(0.0, (win_sum2 - w * mean_w * mean_w) / (w - 1))
        std_w = np.sqrt(var_w)
        ann_vol = std_w * math.sqrt(252.0)
        zscores = np.where(std_w > 1e-9, (rets[w - 1 :] - mean_w) / std_w, 0.0)
        cep_hits = int(np.sum((ann_vol > 0.28) | (np.abs(zscores) > 2.5)))
        elapsed = time.perf_counter() - t0

        eps = n_events / max(elapsed, 1e-9)
        return {
            "measurement_scope": "single-process NumPy vectorized kernel",
            "batch_size": n_events,
            "events_tested": n_events,
            "elapsed_ms": round(elapsed * 1000.0, 2),
            "throughput_events_per_sec": int(eps),
            "avg_latency_us": round((elapsed * 1e6) / n_events, 3),
            "cep_alerts_detected": cep_hits,
            "meets_100k_eps_target": eps >= 100_000,
        }

    def flush_alerts_to_db(self) -> int:
        """Non-blocking write-behind flush of real-time CEP alerts to warehouse."""
        if not self._pending_db_alerts:
            return 0
        batch = self._pending_db_alerts[:]
        try:
            conn = get_connection(self.db_path)
            try:
                conn.executemany(
                    "INSERT INTO alert_event (rule_code, trade_date, severity, title, detail_json) VALUES (?, ?, ?, ?, ?)",
                    batch,
                )
                conn.commit()
            finally:
                conn.close()
            from services.common.storage_adapters import is_docker_mode, mysql_execute
            if is_docker_mode():
                for r_code, t_dt, sev, ttl, det in batch:
                    mysql_execute(
                        "INSERT INTO alert_event (rule_code, trade_date, severity, title, detail_json) VALUES (%s, %s, %s, %s, %s)",
                        (r_code, str(t_dt)[:10], sev, ttl, det),
                    )
        except Exception:
            return 0
        del self._pending_db_alerts[:len(batch)]
        return len(batch)

    def status(self) -> Dict[str, Any]:
        return {
            "feed_mode": self.feed_mode,
            "ws_clients": len(self.clients),
            "kafka_ready": self.kafka.ready.is_set() if self.kafka is not None else None,
            "events_processed": self.events_processed,
            "cep_alerts_total": self.cep_alerts_total,
            "last_e2e_ms": self.last_e2e_ms,
            "recent_ticks": list(self.recent_ticks)[-20:],
            "recent_cep_alerts": list(self.recent_cep_alerts)[:10],
        }


stream_engine = RealtimeStreamEngine()
