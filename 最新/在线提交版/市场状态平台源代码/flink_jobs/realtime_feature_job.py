"""Apache Flink (PyFlink) Real-Time Market Feature & CEP Alert Job.

Consumes multi-asset tick/daily messages from Kafka (`market.price.dwd`),
computes tumbling/sliding window return, volatility, momentum, and Z-score anomalies,
and emits real-time alerts to Kafka (`regime.alert.ads`) with EXACTLY_ONCE checkpointing.
"""
from __future__ import annotations

import json
import math
import os
import time
from collections import deque
from typing import Any, Deque, Dict, Optional


class StreamingWindowFeatureEngine:
    """Pure-Python stateful window operator shared by PyFlink KeyedProcessFunction & local unit tests."""

    def __init__(self, window_size: int = 20, vol_threshold: float = 0.28, z_threshold: float = 2.5):
        self.window_size = window_size
        self.vol_threshold = vol_threshold
        self.z_threshold = z_threshold
        self.price_buffers: Dict[str, Deque[float]] = {}
        self.return_buffers: Dict[str, Deque[float]] = {}
        self.last_fire = {}

    def process_event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        asset_code = str(event["asset_code"])
        trade_date = str(event["trade_date"])
        price = float(event["value"])
        bar_freq = str(event.get("bar_freq", "1d")).strip().lower()
        if bar_freq not in ("1d", "tick"):
            raise ValueError(f"Unsupported bar_freq: {bar_freq!r}; expected '1d' or 'tick'")

        state_key = f"{asset_code}:{bar_freq}"
        p_buf = self.price_buffers.setdefault(state_key, deque(maxlen=self.window_size + 1))
        r_buf = self.return_buffers.setdefault(state_key, deque(maxlen=self.window_size))

        daily_ret: Optional[float] = None
        if p_buf and p_buf[-1] > 0:
            daily_ret = (price - p_buf[-1]) / p_buf[-1]
            r_buf.append(daily_ret)
        p_buf.append(price)

        mom20 = None
        if bar_freq == "1d" and len(p_buf) > self.window_size and p_buf[0] > 0:
            mom20 = (p_buf[-1] - p_buf[0]) / p_buf[0]

        ann_vol20 = None
        tick_vol_bps = None
        ret_zscore = None
        cep_alert = None
        if len(r_buf) >= 5:
            mean_r = sum(r_buf) / len(r_buf)
            var_r = sum((x - mean_r) ** 2 for x in r_buf) / max(len(r_buf) - 1, 1)
            std_r = math.sqrt(var_r)
            if bar_freq == "1d":
                ann_vol20 = std_r * math.sqrt(252.0)
            else:
                # Intraday tick stream: report 20-tick rolling volatility in bps (never multiply tick std by sqrt(252))
                tick_vol_bps = std_r * 10000.0
            if std_r > 1e-9 and daily_ret is not None:
                ret_zscore = (daily_ret - mean_r) / std_r

            # CEP anomaly rule: volatility spike (1d only) or extreme tail return
            anomaly = (ann_vol20 is not None and ann_vol20 > self.vol_threshold) or (ret_zscore is not None and abs(ret_zscore) > self.z_threshold)
            now = time.time()
            if anomaly and now - self.last_fire.get(state_key, -float("inf")) >= 300:
                self.last_fire[state_key] = now
                cep_alert = {
                    "rule_code": "FLINK_CEP_VOL_ANOMALY",
                    "asset_code": asset_code,
                    "trade_date": trade_date,
                    "bar_freq": bar_freq,
                    "severity": "CRITICAL" if (ret_zscore is not None and abs(ret_zscore) > 3.0) else "WARNING",
                    "ann_vol20": round(ann_vol20, 4) if ann_vol20 is not None else None,
                    "tick_vol_bps": round(tick_vol_bps, 2) if tick_vol_bps is not None else None,
                    "ret_zscore": round(ret_zscore, 4) if ret_zscore is not None else None,
                }

        return {
            "asset_code": asset_code,
            "trade_date": trade_date,
            "bar_freq": bar_freq,
            "value": price,
            "daily_return": round(daily_ret, 6) if daily_ret is not None else None,
            "momentum20": round(mom20, 6) if mom20 is not None else None,
            "ann_vol20": round(ann_vol20, 6) if ann_vol20 is not None else None,
            "tick_vol_bps": round(tick_vol_bps, 2) if tick_vol_bps is not None else None,
            "ret_zscore": round(ret_zscore, 4) if ret_zscore is not None else None,
            "cep_alert": cep_alert,
        }


def make_state_key(event: Dict[str, Any]) -> str:
    """Canonical composite key `(asset_code, bar_freq)` shared by Flink key_by, ValueState, and operator."""
    asset_code = str(event["asset_code"])
    bar_freq = str(event.get("bar_freq", "1d")).strip().lower()
    if bar_freq not in ("1d", "tick"):
        raise ValueError(f"Unsupported bar_freq: {bar_freq!r}; expected '1d' or 'tick'")
    return f"{asset_code}:{bar_freq}"


def process_keyed_json(raw: str, saved_state_json: Optional[str]) -> tuple[str, str]:
    """Stateless-wrapper helper for Flink ValueState restore -> compute -> save (100% unit-testable)."""
    event = json.loads(raw)
    state_key = make_state_key(event)
    engine = StreamingWindowFeatureEngine()
    if saved_state_json:
        prices, returns, last_fire = json.loads(saved_state_json)
        engine.price_buffers[state_key] = deque(prices, maxlen=engine.window_size + 1)
        engine.return_buffers[state_key] = deque(returns, maxlen=engine.window_size)
        if last_fire is not None:
            engine.last_fire[state_key] = last_fire
    result = engine.process_event(event)
    new_state = [
        list(engine.price_buffers[state_key]),
        list(engine.return_buffers[state_key]),
        engine.last_fire.get(state_key),
    ]
    return json.dumps(result, ensure_ascii=False), json.dumps(new_state)


def run_flink_job() -> None:
    """Entrypoint when submitted to Apache Flink cluster (`flink run -d -m flink-jobmanager:8081 -py realtime_feature_job.py`)."""
    from pyflink.common import CheckpointingMode, SimpleStringSchema, Types, WatermarkStrategy
    from pyflink.datastream import StreamExecutionEnvironment
    from pyflink.datastream.connectors.kafka import (
        KafkaOffsetsInitializer,
        KafkaRecordSerializationSchema,
        KafkaSink,
        KafkaSource,
    )

    kafka_servers = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
    env = StreamExecutionEnvironment.get_execution_environment()
    env.set_parallelism(2)
    env.enable_checkpointing(30_000, CheckpointingMode.EXACTLY_ONCE)

    source = (
        KafkaSource.builder()
        .set_bootstrap_servers(kafka_servers)
        .set_topics("market.price.dwd")
        .set_group_id("flink-regime-feature-group")
        .set_starting_offsets(KafkaOffsetsInitializer.latest())
        .set_value_only_deserializer(SimpleStringSchema())
        .build()
    )

    sink = (
        KafkaSink.builder()
        .set_bootstrap_servers(kafka_servers)
        .set_record_serializer(
            KafkaRecordSerializationSchema.builder()
            .set_topic("regime.alert.ads")
            .set_value_serialization_schema(SimpleStringSchema())
            .build()
        )
        .build()
    )

    from pyflink.datastream.functions import KeyedProcessFunction
    from pyflink.datastream.state import ValueStateDescriptor

    class WindowPerAsset(KeyedProcessFunction):
        def open(self, runtime_context):
            self.window = runtime_context.get_state(ValueStateDescriptor("window-and-cooldown-v2", Types.STRING()))

        def process_element(self, raw, ctx):
            result_json, new_state_json = process_keyed_json(raw, self.window.value())
            self.window.update(new_state_json)
            yield result_json

    stream = env.from_source(source, WatermarkStrategy.no_watermarks(), "KafkaMarketPriceSource")
    keyed = stream.key_by(lambda raw: make_state_key(json.loads(raw)), key_type=Types.STRING())
    keyed.process(WindowPerAsset(), output_type=Types.STRING()).name("WindowFeatureAndCEPOperator").sink_to(sink).name("KafkaAlertSink")
    env.execute("FlinkRealtimeMarketFeatureAndCEPJob")


if __name__ == "__main__":
    run_flink_job()
