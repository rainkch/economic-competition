ARG FINTECH_REGISTRY=docker.m.daocloud.io
FROM ${FINTECH_REGISTRY}/library/python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS package
WORKDIR /pkg
COPY infra/fetch.py infra/minio/ ./
RUN python fetch.py minio.deb && dpkg-deb -x minio.deb /extracted

FROM ${FINTECH_REGISTRY}/library/redis:7.4-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe
COPY --from=package /extracted/usr/local/bin/minio /usr/local/bin/minio
ENTRYPOINT ["/usr/local/bin/minio"]
