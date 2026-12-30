ARG FINTECH_REGISTRY=docker.m.daocloud.io
FROM ${FINTECH_REGISTRY}/library/python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

# libgomp1 is required by LightGBM on python:3.12-slim
RUN set -eu; src=/etc/apt/sources.list.d/debian.sources; \
    cp "$src" /tmp/debian.sources; \
    for base in https://mirrors.aliyun.com https://mirrors.tuna.tsinghua.edu.cn https://deb.debian.org; do \
      sed "s|http://deb.debian.org|$base|g" /tmp/debian.sources > "$src"; \
      if apt-get -o Acquire::Retries=1 -o Acquire::https::Timeout=15 update && \
         apt-get -o Acquire::Retries=1 install -y --no-install-recommends libgomp1; then break; fi; \
    done; dpkg-query -W libgomp1; cp /tmp/debian.sources "$src"; rm -rf /var/lib/apt/lists/*

COPY services/requirements.txt /app/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip for index in https://pypi.tuna.tsinghua.edu.cn/simple https://mirrors.aliyun.com/pypi/simple https://pypi.org/simple; do \
      python -m pip install --disable-pip-version-check --index-url "$index" --timeout 35 --retries 1 -r /app/requirements.txt && exit 0; \
    done; exit 1

COPY services /app/services
COPY pipeline /app/pipeline
COPY flink_jobs /app/flink_jobs
COPY openspec /app/openspec

EXPOSE 8000 8001 8002 8003
