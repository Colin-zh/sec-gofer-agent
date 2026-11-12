# syntax=docker/dockerfile:1.7
#
# 两阶段：node 构建 → nginx 托管静态文件 + 反代 /api 与 /ws
#
#   docker build -t sec-web apps/web

FROM node:22-alpine AS build

WORKDIR /app
# 只拷清单，利用层缓存（改源码不重装依赖）
COPY package.json package-lock.json ./
RUN npm ci

COPY tsconfig.json vite.config.ts index.html ./
COPY src ./src
# `public/`（favicon / manifest / 品牌图）必须拷进来 —— `vite build` 会把它
# 原样搬进 `dist/`。漏了这一步的后果不是「图标缺失」，而是 nginx 的
# `try_files` 把 /favicon.png 回落到 index.html → 返回 HTML 当图片 → 破图。
COPY public ./public
RUN npm run build

# ── 运行时：nginx ──────────────────────────────────────
FROM nginx:1.27-alpine AS runtime

COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
