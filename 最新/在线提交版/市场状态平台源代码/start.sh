#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker compose config --quiet
if [ -z "${FINTECH_RAW_DIR:-}" ]; then
  for base in . .. ../..; do
    for dir in "$base/data/raw" "$base/上科大数据合集" "$base/第一届上海科技大学金融科技竞赛数据集/上科大数据合集"; do
      for src in "$dir" "$dir/上科大数据合集"; do
        if [ -d "$src/目标资产价格变量" ] && [ -f "$src/新闻.zip" ] && [ -f "$src/全球资金信息摘要.zip" ]; then
          FINTECH_RAW_DIR=$(cd "$src" && pwd)
          export FINTECH_RAW_DIR
          break 3
        fi
      done
    done
  done
fi
if [ -z "${FINTECH_RAW_DIR:-}" ] && [ -f 上科大数据合集.zip ]; then
  unzip -n 上科大数据合集.zip -d data/competition-input
  export FINTECH_RAW_DIR="$PWD/data/competition-input/上科大数据合集"
fi
if [ -n "${FINTECH_RAW_DIR:-}" ]; then
  for item in 目标资产价格变量 指标集1_数据.xlsx 商品期货日成交额.xlsx 日历数据.xlsx 新闻.zip 科技.csv 公众号.xlsx 全球资金信息摘要.zip; do
    test -e "$FINTECH_RAW_DIR/$item" || { echo "Missing $FINTECH_RAW_DIR/$item"; exit 1; }
  done
elif [ ! -f data/warehouse/fintech_platform.db ] && ! docker volume inspect "${COMPOSE_PROJECT_NAME:-fintech-market-source}_warehouse_data" >/dev/null 2>&1; then
  echo "Provide data/raw or set FINTECH_RAW_DIR to the extracted competition folder."
  exit 1
fi
for registry in ${FINTECH_REGISTRY:-} docker.m.daocloud.io docker.1ms.run docker.io; do
  export FINTECH_REGISTRY="$registry"
  echo "Registry $registry"
  docker compose pull --policy missing mysql clickhouse kafka redis || continue
  docker compose build api-gateway web-frontend flink-jobmanager minio || continue
  docker compose up -d --no-build --pull never --wait
  exec docker compose exec -T api-gateway python -c "import json,urllib.request as u,sys; r=json.load(u.urlopen('http://127.0.0.1:8000/api/v1/system/release',timeout=10));print(r);sys.exit(0 if r.get('aligned') else 1)"
done
exit 1
