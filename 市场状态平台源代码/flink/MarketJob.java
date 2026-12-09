import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

import org.apache.flink.api.common.eventtime.WatermarkStrategy;
import org.apache.flink.api.common.serialization.SimpleStringSchema;
import org.apache.flink.api.common.state.ValueState;
import org.apache.flink.api.common.state.ValueStateDescriptor;
import org.apache.flink.api.java.tuple.Tuple2;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.connector.base.DeliveryGuarantee;
import org.apache.flink.connector.kafka.sink.KafkaRecordSerializationSchema;
import org.apache.flink.connector.kafka.sink.KafkaSink;
import org.apache.flink.connector.kafka.source.KafkaSource;
import org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer;
import org.apache.flink.kafka.shaded.org.apache.kafka.clients.consumer.OffsetResetStrategy;
import org.apache.flink.shaded.jackson2.com.fasterxml.jackson.databind.JsonNode;
import org.apache.flink.shaded.jackson2.com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.flink.streaming.api.environment.CheckpointConfig;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;

public class MarketJob {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final long DAY_MS = 86_400_000L;
    private static final long CLOSE_GRACE_MS = 60_000L;

    public static class Window {
        public List<Double> closes = new ArrayList<>();
        public int day = Integer.MIN_VALUE;
        public boolean finalized;
        public double open, high, low, close;
        public long openTime, closeTime, count, lastAlert, timer;
        public String lastAssetCode, lastTradeDate, lastSeries;
    }

    static String key(Tuple2<String, JsonNode> pair) {
        JsonNode tick = pair.f1;
        return tick.path("series").asText("market") + ":" + tick.path("asset_code").asText();
    }

    static class Features extends KeyedProcessFunction<String, Tuple2<String, JsonNode>, String> {
        private static final long serialVersionUID = 1L;
        private transient ValueState<Window> state;

        @Override public void open(Configuration config) {
            state = getRuntimeContext().getState(new ValueStateDescriptor<>("daily-window", Window.class));
        }

        private static String fmt(Double v, double scale) {
            if (v == null) return "null";
            return Double.toString(Math.rint(v * scale) / scale);
        }

        private static void finalizeDay(Window w, long now, Collector<String> out) {
            if (w.finalized) return;
            w.finalized = true;
            String a = w.lastAssetCode == null ? "" : w.lastAssetCode;
            String d = w.lastTradeDate == null ? "" : w.lastTradeDate;
            String s = w.lastSeries == null ? "market" : w.lastSeries;
            String synth = "{\"asset_code\":\"" + a + "\",\"trade_date\":\"" + d + "\",\"series\":\"" + s + "\",\"value\":" + w.close + "}";
            out.collect(buildResultJson(w, synth, a, d, now, "day_closed", null));
        }

        @Override public void processElement(Tuple2<String, JsonNode> pair, Context ctx, Collector<String> out) throws Exception {
            long started = System.nanoTime();
            String rawTick = pair.f0;
            JsonNode tick = pair.f1;
            if (!tick.hasNonNull("asset_code") || !tick.path("value").isNumber()) return;
            final String dateStr = tick.path("trade_date").asText();
            final int day;
            try {
                day = Math.toIntExact(LocalDate.parse(dateStr).toEpochDay());
            } catch (RuntimeException invalidDate) {
                return;
            }
            final double price = tick.path("value").asDouble();
            if (!Double.isFinite(price)) return;
            long now = ctx.timerService().currentProcessingTime();
            long ts = tick.path("event_ms").asLong(now);
            Window w = state.value();
            if (w == null) w = new Window();
            if (day < w.day || (day == w.day && w.finalized)) {
                out.collect("{\"kind\":\"late_tick\",\"tick\":" + rawTick + "}");
                return;
            }
            if (day > w.day) {
                if (w.count > 0) {
                    finalizeDay(w, now, out);
                    w.closes.add(w.close);
                    if (w.closes.size() > 20) w.closes.remove(0);
                }
                if (w.timer > 0) ctx.timerService().deleteProcessingTimeTimer(w.timer);
                w.day = day;
                w.finalized = false;
                w.count = 0;
                w.timer = tick.path("realtime").asBoolean() ? (day + 1L) * DAY_MS + CLOSE_GRACE_MS : 0;
                if (w.timer > 0) ctx.timerService().registerProcessingTimeTimer(w.timer);
            }
            if (w.count == 0) {
                w.open = w.high = w.low = w.close = price;
                w.openTime = w.closeTime = ts;
            }
            if (ts < w.openTime) {
                w.open = price;
                w.openTime = ts;
            }
            if (ts >= w.closeTime) {
                w.close = price;
                w.closeTime = ts;
            }
            w.high = Math.max(w.high, price);
            w.low = Math.min(w.low, price);
            w.count++;
            String assetCode = tick.path("asset_code").asText();
            w.lastAssetCode = assetCode;
            w.lastTradeDate = dateStr;
            w.lastSeries = tick.path("series").asText("market");
            double computeMs = (System.nanoTime() - started) / 1_000_000.0;
            String outJson = buildResultJson(w, rawTick, assetCode, dateStr, now, "tick", computeMs);
            state.update(w);
            out.collect(outJson);
        }

        @Override public void onTimer(long timestamp, OnTimerContext ctx, Collector<String> out) throws Exception {
            Window w = state.value();
            if (w != null && w.timer == timestamp) {
                finalizeDay(w, timestamp, out);
                state.update(w);
            }
        }

        private static String buildResultJson(Window w, String rawTick, String assetCode, String dateStr, long now, String kind, Double computeMs) {
            Double ret = null, mom = null, vol = null, z = null;
            int n = w.closes.size();
            double last = n > 0 ? w.closes.get(n - 1) : 0;
            if (last > 0) ret = (w.close - last) / last;
            if (n == 20 && w.closes.get(0) > 0) mom = (w.close - w.closes.get(0)) / w.closes.get(0);
            if (n >= 5) {
                int count = 0;
                double mean = 0, m2 = 0;
                for (int i = 0; i < n; i++) {
                    double a = w.closes.get(i), b = i + 1 < n ? w.closes.get(i + 1) : w.close;
                    if (a <= 0) continue;
                    double r = (b - a) / a;
                    double delta = r - mean;
                    mean += delta / ++count;
                    m2 += delta * (r - mean);
                }
                if (count >= 5) {
                    double sd = Math.sqrt(m2 / (count - 1));
                    vol = sd * Math.sqrt(252);
                    if (ret != null && sd > 1e-9) z = (ret - mean) / sd;
                }
            }
            String cepJson = "null";
            if ("tick".equals(kind) && vol != null && (vol > .28 || (z != null && Math.abs(z) > 2.5))
                    && now - w.lastAlert >= 300000) {
                w.lastAlert = now;
                String sev = (z != null && Math.abs(z) > 3) ? "CRITICAL" : "WARNING";
                cepJson = "{\"rule_code\":\"FLINK_CEP_VOL_ANOMALY\",\"asset_code\":\"" + assetCode
                    + "\",\"trade_date\":\"" + dateStr + "\",\"severity\":\"" + sev
                    + "\",\"ann_vol20\":" + fmt(vol, 1e4) + ",\"ret_zscore\":" + fmt(z, 1e4) + "}";
            }
            StringBuilder sb = new StringBuilder(320);
            sb.append("{\"kind\":\"").append(kind)
              .append("\",\"tick\":").append(rawTick)
              .append(",\"open\":").append(w.open)
              .append(",\"high\":").append(w.high)
              .append(",\"low\":").append(w.low)
              .append(",\"close\":").append(w.close)
              .append(",\"count\":").append(w.count)
              .append(",\"cep_alert\":").append(cepJson)
              .append(",\"daily_return\":").append(fmt(ret, 1e6))
              .append(",\"momentum20\":").append(fmt(mom, 1e6))
              .append(",\"ann_vol20\":").append(fmt(vol, 1e6))
              .append(",\"ret_zscore\":").append(fmt(z, 1e4));
            if (computeMs != null) {
                sb.append(",\"feature_compute_ms\":").append(Math.rint(computeMs * 1000.0) / 1000.0);
            }
            sb.append('}');
            return sb.toString();
        }
    }

    public static void main(String[] args) throws Exception {
        String brokers = System.getenv().getOrDefault("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092");
        int parallelism = Integer.parseInt(System.getenv().getOrDefault("FLINK_PARALLELISM", "4"));
        StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment();
        env.setParallelism(parallelism);
        env.setBufferTimeout(5);
        env.enableCheckpointing(10_000);
        env.getCheckpointConfig().setCheckpointStorage("file:///opt/flink/checkpoints");
        env.getCheckpointConfig().enableExternalizedCheckpoints(
            CheckpointConfig.ExternalizedCheckpointCleanup.RETAIN_ON_CANCELLATION);
        KafkaSource<String> source = KafkaSource.<String>builder().setBootstrapServers(brokers)
            .setTopics("market.price.dwd").setGroupId("flink-daily-market-v2")
            .setStartingOffsets(OffsetsInitializer.committedOffsets(OffsetResetStrategy.EARLIEST))
            .setProperty("fetch.min.bytes", "1")
            .setProperty("fetch.max.wait.ms", "5")
            .setProperty("max.partition.fetch.bytes", "4194304")
            .setProperty("max.poll.records", "5000")
            .setValueOnlyDeserializer(new SimpleStringSchema()).build();
        KafkaSink<String> sink = KafkaSink.<String>builder().setBootstrapServers(brokers)
            .setDeliveryGuarantee(DeliveryGuarantee.AT_LEAST_ONCE)
            .setProperty("linger.ms", "3")
            .setProperty("batch.size", "524288")
            .setProperty("buffer.memory", "134217728")
            .setProperty("acks", "1")
            .setRecordSerializer(KafkaRecordSerializationSchema.builder().setTopic("market.features.dwd")
                .setValueSerializationSchema(new SimpleStringSchema()).build()).build();
        env.fromSource(source, WatermarkStrategy.noWatermarks(), "market-kafka").uid("market-kafka")
            .flatMap((String raw, Collector<Tuple2<String, JsonNode>> out) -> {
                try {
                    JsonNode tick = JSON.readTree(raw);
                    if (tick != null && tick.isObject()) out.collect(Tuple2.of(raw, tick));
                } catch (org.apache.flink.shaded.jackson2.com.fasterxml.jackson.core.JsonProcessingException invalid) {
                    // A malformed message must not restart the streaming job.
                }
            }).returns(Types.TUPLE(Types.STRING, Types.GENERIC(JsonNode.class))).uid("decode-json")
            .keyBy(MarketJob::key).process(new Features()).name("Trading day OHLC and rolling features").uid("daily-features")
            .sinkTo(sink).name("Features to Kafka").uid("features-kafka");
        env.execute("FlinkDailyMarketFeatures");
    }
}
