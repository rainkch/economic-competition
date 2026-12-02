"""Apache Flink (PyFlink) Real-Time Market Feature & CEP Alert Job.

Consumes multi-asset tick/daily messages from Kafka (`market.price.dwd`),
computes tumbling/sliding window return, volatility, momentum, and Z-score anomalies,
and emits real-time alerts to Kafka (`regime.alert.ads`) with EXACTLY_ONCE checkpointing.
"""
from __future__ import annotations

import json
import math
import os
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

    def process_event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        asset_code = str(event["asset_code"])
        trade_date = str(event["trade_date"])
        price = float(event["value"])

        p_buf = self.price_buffers.setdefault(asset_code, deque(maxlen=self.window_size + 1))
        r_buf = self.return_buffers.setdefault(asset_code, deque(maxlen=self.window_size))

        daily_ret: Optional[float] = None
        if p_buf and p_buf[-1] > 0:
            daily_ret = (price - p_buf[-1]) / p_buf[-1]
            r_buf.append(daily_ret)
        p_buf.append(price)

        mom20 = None
        if len(p_buf) > self.window_size and p_buf[0] > 0:
            mom20 = (p_buf[-1] - p_buf[0]) / p_buf[0]

        ann_vol20 = None
        ret_zscore = None
        cep_alert = None
        if len(r_buf) >= 5:
            mean_r = sum(r_buf) / len(r_buf)
            var_r = sum((x - mean_r) ** 2 for x in r_buf) / max(len(r_buf) - 1, 1)
            std_r = math.sqrt(var_r)
            ann_vol20 = std_r * math.sqrt(252.0)
            if std_r > 1e-9 and daily_ret is not None:
                ret_zscore = (daily_ret - mean_r) / std_r

            # CEP anomaly rule: volatility spike or extreme tail return
            if ann_vol20 > self.vol_threshold or (ret_zscore is not None and abs(ret_zscore) > self.z_threshold):
                cep_alert = {
                    "rule_code": "FLINK_CEP_VOL_ANOMALY",
                    "asset_code": asset_code,
                    "trade_date": trade_date,
                    "severity": "CRITICAL" if (ret_zscore is not None and abs(ret_zscore) > 3.0) else "WARNING",
                    "ann_vol20": round(ann_vol20, 4),
                    "ret_zscore": round(ret_zscore, 4) if ret_zscore is not None else None,
                }

        return {
            "asset_code": asset_code,
            "trade_date": trade_date,
            "value": price,
            "daily_return": round(daily_ret, 6) if daily_ret is not None else None,
            "momentum20": round(mom20, 6) if mom20 is not None else None,
            "ann_vol20": round(ann_vol20, 6) if ann_vol20 is not None else None,
            "ret_zscore": round(ret_zscore, 4) if ret_zscore is not None else None,
            "cep_alert": cep_alert,
        }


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

    engine = StreamingWindowFeatureEngine()

    def _transform(raw_json: str) -> str:
        event = json.loads(raw_json)
        return json.dumps(engine.process_event(event), ensure_ascii=False)

    stream = env.from_source(source, WatermarkStrategy.no_watermarks(), "KafkaMarketPriceSource")
    stream.map(_transform, output_type=Types.STRING()).name("WindowFeatureAndCEPOperator").sink_to(sink).name("KafkaAlertSink")
    env.execute("FlinkRealtimeMarketFeatureAndCEPJob")


if __name__ == "__main__":
    run_flink_job()
