FROM python:3.12-slim AS package
WORKDIR /pkg
COPY infra/fetch.py infra/minio/ ./
RUN python fetch.py minio.deb && dpkg-deb -x minio.deb /extracted

FROM redis:7.4-alpine
COPY --from=package /extracted/usr/local/bin/minio /usr/local/bin/minio
ENTRYPOINT ["/usr/local/bin/minio"]
