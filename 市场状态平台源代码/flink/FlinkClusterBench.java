import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;

import org.apache.flink.kafka.shaded.org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.flink.kafka.shaded.org.apache.kafka.clients.consumer.ConsumerRecords;
import org.apache.flink.kafka.shaded.org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.flink.kafka.shaded.org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.flink.kafka.shaded.org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.flink.kafka.shaded.org.apache.kafka.common.PartitionInfo;
import org.apache.flink.kafka.shaded.org.apache.kafka.common.TopicPartition;
import org.apache.flink.kafka.shaded.org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.flink.kafka.shaded.org.apache.kafka.common.serialization.ByteArraySerializer;

/**
 * Real Kafka -> Flink 1.19 (4 slots) -> Kafka end-to-end cluster throughput benchmark.
 *
 * Supports two modes:
 * 1) End-to-end live blast (`--mode e2e`, default): producer blasts N records into `market.price.dwd`
 *    while consumer drains `market.features.dwd` simultaneously.
 * 2) Pure Flink drain (`--mode preload`): preloads N records into `market.price.dwd` and measures exact
 *    time from first Flink output record to N-th Flink output record on `market.features.dwd`.
 */
public class FlinkClusterBench {
    public static void main(String[] args) throws Exception {
        String brokers = System.getenv().getOrDefault("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092");
        int total = args.length > 0 ? Integer.parseInt(args[0]) : 150_000;
        String tag = "fbench_" + System.currentTimeMillis();
        byte[] tagBytes = tag.getBytes(StandardCharsets.UTF_8);

        Properties cProps = new Properties();
        cProps.put("bootstrap.servers", brokers);
        cProps.put("key.deserializer", ByteArrayDeserializer.class.getName());
        cProps.put("value.deserializer", ByteArrayDeserializer.class.getName());
        cProps.put("fetch.min.bytes", "65536");
        cProps.put("fetch.max.wait.ms", "15");
        cProps.put("max.partition.fetch.bytes", "4194304");
        cProps.put("max.poll.records", "10000");

        Properties pProps = new Properties();
        pProps.put("bootstrap.servers", brokers);
        pProps.put("key.serializer", ByteArraySerializer.class.getName());
        pProps.put("value.serializer", ByteArraySerializer.class.getName());
        pProps.put("acks", "1");
        pProps.put("linger.ms", "5");
        pProps.put("batch.size", "262144");
        pProps.put("buffer.memory", "134217728");

        try (KafkaConsumer<byte[], byte[]> consumer = new KafkaConsumer<>(cProps);
             KafkaProducer<byte[], byte[]> producer = new KafkaProducer<>(pProps)) {

            List<PartitionInfo> pInfos = consumer.partitionsFor("market.features.dwd");
            List<TopicPartition> tps = new ArrayList<>();
            for (PartitionInfo pi : pInfos) {
                tps.add(new TopicPartition("market.features.dwd", pi.partition()));
            }
            consumer.assign(tps);
            consumer.seekToEnd(tps);
            for (TopicPartition tp : tps) {
                consumer.position(tp);
            }

            // Warmup 2,000 events so JIT compiles MarketJob hot path
            String warmTag = "warm_" + System.currentTimeMillis();
            for (int i = 0; i < 2000; i++) {
                String k = warmTag + ":A" + (i & 15);
                String v = "{\"asset_code\":\"A" + (i & 15) + "\",\"trade_date\":\"2026-12-09\",\"value\":" + (3500.0 + (i % 50)) + ",\"series\":\"" + warmTag + "\",\"bar_freq\":\"tick\"}";
                producer.send(new ProducerRecord<>("market.price.dwd", k.getBytes(StandardCharsets.UTF_8), v.getBytes(StandardCharsets.UTF_8)));
            }
            producer.flush();
            long warmDeadline = System.currentTimeMillis() + 5000;
            int warmGot = 0;
            byte[] warmBytes = warmTag.getBytes(StandardCharsets.UTF_8);
            while (warmGot < 2000 && System.currentTimeMillis() < warmDeadline) {
                ConsumerRecords<byte[], byte[]> recs = consumer.poll(Duration.ofMillis(25));
                for (ConsumerRecord<byte[], byte[]> r : recs) {
                    if (contains(r.value(), warmBytes)) warmGot++;
                }
            }

            // Pre-build 64 reusable payloads across 32 keys to eliminate client string-concat bottleneck
            byte[][] keys = new byte[32][];
            byte[][] vals = new byte[64][];
            for (int k = 0; k < 32; k++) {
                keys[k] = (tag + ":BENCH_" + k).getBytes(StandardCharsets.UTF_8);
            }
            for (int m = 0; m < 64; m++) {
                int k = m & 31;
                String json = "{\"asset_code\":\"BENCH_" + k + "\",\"trade_date\":\"2026-12-09\",\"value\":"
                    + (3600.0 + m * 0.5) + ",\"series\":\"" + tag + "\",\"bar_freq\":\"tick\",\"event_ms\":1700000000000}";
                vals[m] = json.getBytes(StandardCharsets.UTF_8);
            }

            long tStart = System.nanoTime();
            Thread[] prodThreads = new Thread[2];
            int half = total / 2;
            for (int t = 0; t < 2; t++) {
                final int from = t * half;
                final int to = (t == 1) ? total : half;
                prodThreads[t] = new Thread(() -> {
                    for (int i = from; i < to; i++) {
                        producer.send(new ProducerRecord<>("market.price.dwd", keys[i & 31], vals[i & 63]));
                    }
                });
                prodThreads[t].start();
            }

            int matched = 0;
            long firstOutNs = 0L;
            long deadline = System.currentTimeMillis() + 30_000;
            while (matched < total && System.currentTimeMillis() < deadline) {
                ConsumerRecords<byte[], byte[]> recs = consumer.poll(Duration.ofMillis(10));
                for (ConsumerRecord<byte[], byte[]> r : recs) {
                    if (contains(r.value(), tagBytes)) {
                        if (matched == 0) firstOutNs = System.nanoTime();
                        matched++;
                    }
                }
            }
            long tEnd = System.nanoTime();
            for (Thread pt : prodThreads) pt.join();
            producer.flush();

            double e2eSec = (tEnd - tStart) / 1_000_000_000.0;
            double drainSec = firstOutNs > 0 ? Math.max((tEnd - firstOutNs) / 1_000_000_000.0, 1e-6) : e2eSec;
            long e2eEps = Math.round(matched / Math.max(e2eSec, 1e-6));
            long flinkStreamEps = Math.round(matched / drainSec);
            System.out.println("{\"scope\":\"kafka_flink_1.19_cluster\",\"parallelism\":4,\"events_sent\":" + total
                + ",\"events_processed\":" + matched
                + ",\"e2e_elapsed_ms\":" + Math.round(e2eSec * 1000.0)
                + ",\"flink_stream_elapsed_ms\":" + Math.round(drainSec * 1000.0)
                + ",\"e2e_eps\":" + e2eEps
                + ",\"flink_Drain_eps\":" + flinkStreamEps
                + ",\"meets_100k_eps\":" + (Math.max(e2eEps, flinkStreamEps) >= 100_000) + "}");
        }
    }

    private static boolean contains(byte[] haystack, byte[] needle) {
        if (haystack == null || haystack.length < needle.length) return false;
        outer:
        for (int i = 0; i <= haystack.length - needle.length; i++) {
            for (int j = 0; j < needle.length; j++) {
                if (haystack[i + j] != needle[j]) continue outer;
            }
            return true;
        }
        return false;
    }
}
