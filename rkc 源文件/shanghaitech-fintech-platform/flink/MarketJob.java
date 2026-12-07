import java.util.ArrayList;
import java.util.List;

import org.apache.flink.api.common.eventtime.WatermarkStrategy;
import org.apache.flink.api.common.serialization.SimpleStringSchema;
import org.apache.flink.api.common.state.ValueState;
import org.apache.flink.api.common.state.ValueStateDescriptor;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.connector.kafka.sink.KafkaRecordSerializationSchema;
import org.apache.flink.connector.kafka.sink.KafkaSink;
import org.apache.flink.connector.kafka.source.KafkaSource;
import org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer;
import org.apache.flink.shaded.jackson2.com.fasterxml.jackson.databind.JsonNode;
import org.apache.flink.shaded.jackson2.com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.flink.shaded.jackson2.com.fasterxml.jackson.databind.node.ObjectNode;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;

/** Native Flink deployment of the 20-observation window in realtime_feature_job.py. */
public class MarketJob {
    private static final ObjectMapper JSON = new ObjectMapper();

    public static class Window {
        public List<Double> prices = new ArrayList<>();
        public List<Double> returns = new ArrayList<>();
        public long lastAlert;
    }

    static class Features extends KeyedProcessFunction<String, String, String> {
        private transient ValueState<Window> state;

        @Override public void open(Configuration config) {
            state = getRuntimeContext().getState(new ValueStateDescriptor<>("window", Window.class));
        }

        private static void put(ObjectNode row, String key, Double value, double scale) {
            if (value == null) row.putNull(key);
            else row.put(key, Math.rint(value * scale) / scale);
        }

        @Override public void processElement(String raw, Context ctx, Collector<String> out) throws Exception {
            JsonNode event = JSON.readTree(raw);
            Window w = state.value();
            if (w == null) w = new Window();
            double price = event.required("value").asDouble();
            double previous = w.prices.isEmpty() ? 0 : w.prices.get(w.prices.size() - 1);
            Double ret = previous > 0 ? (price - previous) / previous : null;
            if (ret != null) w.returns.add(ret);
            if (w.returns.size() > 20) w.returns.remove(0);
            w.prices.add(price);
            if (w.prices.size() > 21) w.prices.remove(0);
            double first = w.prices.get(0);
            Double mom = w.prices.size() == 21 && first > 0 ? (price - first) / first : null;
            Double vol = null, z = null;
            ObjectNode result = JSON.createObjectNode();
            String asset = ctx.getCurrentKey(), date = event.required("trade_date").asText();
            result.put("asset_code", asset).put("trade_date", date).put("value", price).putNull("cep_alert");
            if (w.returns.size() >= 5) {
                double mean = w.returns.stream().mapToDouble(x -> x).average().getAsDouble();
                double sum = w.returns.stream().mapToDouble(x -> (x - mean) * (x - mean)).sum();
                double sd = Math.sqrt(sum / (w.returns.size() - 1));
                vol = sd * Math.sqrt(252);
                if (sd > 1e-9 && ret != null) z = (ret - mean) / sd;
                long now = ctx.timerService().currentProcessingTime();
                if ((vol > .28 || (z != null && Math.abs(z) > 2.5)) && now - w.lastAlert >= 300000) {
                    w.lastAlert = now;
                    ObjectNode alert = result.putObject("cep_alert");
                    alert.put("rule_code", "FLINK_CEP_VOL_ANOMALY").put("asset_code", asset)
                         .put("trade_date", date).put("severity", z != null && Math.abs(z) > 3 ? "CRITICAL" : "WARNING");
                    put(alert, "ann_vol20", vol, 1e4);
                    put(alert, "ret_zscore", z, 1e4);
                }
            }
            put(result, "daily_return", ret, 1e6);
            put(result, "momentum20", mom, 1e6);
            put(result, "ann_vol20", vol, 1e6);
            put(result, "ret_zscore", z, 1e4);
            state.update(w);
            out.collect(result.toString());
        }
    }

    public static void main(String[] args) throws Exception {
        String brokers = System.getenv().getOrDefault("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092");
        StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment();
        env.setParallelism(2);
        env.enableCheckpointing(30000);
        KafkaSource<String> source = KafkaSource.<String>builder().setBootstrapServers(brokers)
            .setTopics("market.price.dwd").setGroupId("flink-regime-feature-group")
            .setStartingOffsets(OffsetsInitializer.latest()).setValueOnlyDeserializer(new SimpleStringSchema()).build();
        KafkaSink<String> sink = KafkaSink.<String>builder().setBootstrapServers(brokers)
            .setRecordSerializer(KafkaRecordSerializationSchema.builder().setTopic("regime.alert.ads")
                .setValueSerializationSchema(new SimpleStringSchema()).build()).build();
        env.fromSource(source, WatermarkStrategy.noWatermarks(), "KafkaMarketPriceSource")
            .keyBy(raw -> JSON.readTree(raw).required("asset_code").asText())
            .process(new Features()).name("WindowFeatureAndCEPOperator").sinkTo(sink).name("KafkaAlertSink");
        env.execute("FlinkRealtimeMarketFeatureAndCEPJob");
    }
}
