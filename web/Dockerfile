# Dashboard: build with node, serve with nginx (which proxies /api to the api service).
# Build context is the repo root (the Results page reads results/summary.json).
FROM node:24-alpine AS build
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
COPY results/summary.json /app/results/summary.json
ARG VITE_DATA_SOURCE=live
ENV VITE_DATA_SOURCE=$VITE_DATA_SOURCE
RUN npm run build

FROM nginx:1.27-alpine
COPY web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/web/dist /usr/share/nginx/html
