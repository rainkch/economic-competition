#!/bin/sh
set -eu
api=http://flink-jobmanager:8081
running() {
  curl -fsS "$api/jobs/overview" | tr -d '[:space:]' | grep -Eq '"name":"FlinkRealtimeMarketFeatureAndCEPJob",[^{}]*"state":"RUNNING",[^{}]*"tasks":\{[^}]*"running":[1-9]'
}
if running; then echo "Existing Flink job is RUNNING"; exit 0; fi
flink run -d -m flink-jobmanager:8081 -c MarketJob /opt/flink/usrlib/job.jar
for i in $(seq 1 60); do
  if running; then echo "Flink job is RUNNING"; exit 0; fi
  sleep 2
done
curl -fsS "$api/jobs/overview"
exit 1
