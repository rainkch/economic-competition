#!/bin/sh
set -eu

api=http://flink-jobmanager:8081
job=FlinkDailyMarketFeatures
checkpoint_dir=/opt/flink/checkpoints

jobs() {
  curl -fsS --max-time 4 "$api/jobs/overview" | tr -d '\n\r '
}

if [ "${1:-}" = "--check" ]; then
  jobs | grep -Eq '"name":"FlinkDailyMarketFeatures",[^{}]*"state":"RUNNING",[^{}]*"tasks":\{[^}]*"running":[1-9]'
  exit
fi

while :; do
  if status="$(jobs)" && [ -n "$status" ] &&
     ! printf '%s\n' "$status" | grep -Eq '"name":"FlinkDailyMarketFeatures",[^{}]*"state":"(CREATED|INITIALIZING|RUNNING|FAILING|RESTARTING|RECONCILING|CANCELLING)"'; then
    slots="$(curl -fsS --max-time 4 "$api/overview" || true)"
    if printf '%s\n' "$slots" | grep -Eq '"slots-available":[4-9]'; then
      checkpoint="$(find "$checkpoint_dir" -name _metadata -type f -printf '%T@ %p\n' | sort -nr | head -n 1 | cut -d ' ' -f2-)"
      set --
      if [ -n "$checkpoint" ]; then
        echo "Restoring $job from $checkpoint"
        set -- -s "file://${checkpoint%/_metadata}"
      fi
      if ! flink run -d -m flink-jobmanager:8081 "$@" -c MarketJob /opt/flink/usrlib/job.jar; then
        sleep 5
      fi
    fi
  fi
  sleep 2
done
