FROM node:20-alpine AS builder
WORKDIR /app
COPY package.json package-lock.json ./
# Mirror reachable from mainland China; override with --build-arg NPM_REGISTRY=https://registry.npmjs.org
ARG NPM_REGISTRY=https://registry.npmmirror.com
RUN npm ci --no-audit --no-fund --registry="$NPM_REGISTRY" --fetch-timeout=30000 --fetch-retries=5
COPY . .
RUN mkdir -p public/vendor && cp node_modules/echarts/dist/echarts.min.js public/vendor/echarts.min.js && npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html
COPY --from=builder /app/public /usr/share/nginx/html/static
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
