ARG FINTECH_REGISTRY=docker.m.daocloud.io
FROM ${FINTECH_REGISTRY}/library/node:20-alpine@sha256:fb4cd12c85ee03686f6af5362a0b0d56d50c58a04632e6c0fb8363f609372293 AS builder
WORKDIR /app
COPY package.json package-lock.json ./
# Mirror reachable from mainland China; override with --build-arg NPM_REGISTRY=https://registry.npmjs.org
ARG NPM_REGISTRY=https://registry.npmmirror.com
RUN for registry in "$NPM_REGISTRY" https://registry.npmjs.org; do \
      npm ci --no-audit --no-fund --registry="$registry" --replace-registry-host=always --fetch-timeout=30000 --fetch-retries=1 && exit 0; \
    done; exit 1
COPY . .
RUN mkdir -p public/vendor && cp node_modules/echarts/dist/echarts.min.js public/vendor/echarts.min.js && npm run build

FROM ${FINTECH_REGISTRY}/library/nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html
COPY --from=builder /app/public /usr/share/nginx/html/static
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
