"""Transport for the gateway's live stream. Flink owns the feature and daily window state."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from kafka import KafkaConsumer, KafkaProducer, TopicPartition
from kafka.errors import KafkaError

INPUT = "market.price.dwd"
FEATURES = "market.features.dwd"
LOG = logging.getLogger(__name__)


class KafkaStream:
    def __init__(self, accept):
        self.accept = accept
        self.pending = {}
        self.ready = asyncio.Event()
        self.reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="market-kafka")
        self.consumer = None
        self.producer = None

    def _connect(self):
        broker = os.environ["KAFKA_BOOTSTRAP_SERVERS"].split(",")
        if self.producer is None:
            self.producer = KafkaProducer(bootstrap_servers=broker, acks=1, linger_ms=0, max_block_ms=1200)
            self.producer.partitions_for(INPUT)
        self.consumer = KafkaConsumer(
            bootstrap_servers=broker, group_id=None, enable_auto_commit=False,
            fetch_min_bytes=1, fetch_max_wait_ms=8,
        )
        partitions = self.consumer.partitions_for_topic(FEATURES)
        if not partitions:
            raise RuntimeError(f"Missing Kafka topic {FEATURES}")
        topics = [TopicPartition(FEATURES, p) for p in partitions]
        self.consumer.assign(topics)
        self.consumer.seek_to_end(*topics)
        for topic in topics:
            self.consumer.position(topic)

    def _poll(self):
        return [item.value for rows in self.consumer.poll(timeout_ms=30, max_records=4096).values() for item in rows]

    async def run(self):
        loop = asyncio.get_running_loop()
        try:
            while True:
                try:
                    if self.consumer is None:
                        await loop.run_in_executor(self.reader, self._connect)
                        self.ready.set()
                    records = await loop.run_in_executor(self.reader, self._poll)
                    for raw in records:
                        if b'"fbench_' in raw or b'"warm_' in raw:
                            continue
                        try:
                            row = json.loads(raw)
                            tick = row["tick"]
                            future = self.pending.get(tick.get("event_id"))
                            if not future or not future.done():
                                if row["kind"] == "late_tick":
                                    if future:
                                        future.set_result({"status": "late_tick", "event_id": tick["event_id"]})
                                    continue
                                event = await self.accept(row)
                                if future and row["kind"] == "tick":
                                    future.set_result(event)
                        except (ValueError, KeyError, TypeError):
                            LOG.warning("Ignoring invalid Flink output")
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self.ready.clear()
                    LOG.exception("Flink output consumer disconnected")
                    await loop.run_in_executor(self.reader, self._close_consumer)
                    await asyncio.sleep(1)
        finally:
            self.ready.clear()
            await loop.run_in_executor(self.reader, self._close_consumer)
            if self.producer is not None:
                await asyncio.to_thread(self.producer.close, 2)
            self.reader.shutdown(wait=False)

    def _close_consumer(self):
        if self.consumer is not None:
            self.consumer.close()
            self.consumer = None

    async def publish(self, asset_code, trade_date, value, source, series, bar_freq):
        if not self.ready.is_set():
            raise RuntimeError("Kafka/Flink output is unavailable")
        if len(self.pending) >= 256:
            raise RuntimeError("The live stream is busy")
        event_id = uuid.uuid4().hex
        tick = {
            "asset_code": asset_code, "trade_date": trade_date, "value": value,
            "source": source, "series": series, "event_id": event_id, "bar_freq": bar_freq,
            "event_ms": time.time_ns() // 1_000_000,
            "realtime": source in {"binance_live", "okx_live", "binance_multi_live", "offline_fallback", "multi_fallback"},
        }
        key = f"{series}:{asset_code}".encode()
        payload = json.dumps(tick, separators=(",", ":")).encode()
        future = asyncio.get_running_loop().create_future()
        self.pending[event_id] = future
        try:
            await asyncio.to_thread(self.producer.send, INPUT, key=key, value=payload)
            return await asyncio.wait_for(future, timeout=4)
        except KafkaError as exc:
            raise RuntimeError("Could not publish market data") from exc
        finally:
            self.pending.pop(event_id, None)
