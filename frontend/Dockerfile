# syntax=docker/dockerfile:1.6
# ============================================================
# Frontend (Vite + React) — multi-stage build
# Stage 1: build static assets ra /dist
# Stage 2: serve qua nginx:alpine (port 80 nội bộ container)
#
# Cách dùng:
#   - Khi chạy bằng docker compose (root project), nginx-gateway sẽ
#     proxy đến service `frontend` ở cổng 80 nội bộ.
#   - Truy cập web: http://localhost:8080
#
# Lưu ý: khi build, VITE_API_URL được truyền qua --build-arg.
# Frontend bundle sẽ gọi thẳng nginx-gateway (cùng network).
# ============================================================

# ===== Stage 1: build =====
FROM node:20-alpine AS builder

WORKDIR /home/app

# Cài deps trước để tận dụng Docker layer cache
COPY package.json package-lock.json* ./
RUN npm ci --no-audit --no-fund

# Copy toàn bộ source + build production
COPY . .

# Khi build Docker, bật same-origin gateway mode (relative URLs: /auth, /chats, /api/chat).
# Trình duyệt gọi trực tiếp cổng gateway đang mở (localhost:8080 hoặc 127.0.0.1:8080),
# không nhúng hardcoded backend ports 8001/8002/8003 vào bundle.
ARG VITE_USE_GATEWAY=true
ARG VITE_CANONICAL_ORIGIN=http://localhost:8080
ENV VITE_USE_GATEWAY=$VITE_USE_GATEWAY
ENV VITE_CANONICAL_ORIGIN=$VITE_CANONICAL_ORIGIN

RUN npm run build

# ===== Stage 2: serve static qua nginx =====
FROM nginx:1.27-alpine

# Copy bundle Vite đã build sang nginx html dir
COPY --from=builder /home/app/dist /usr/share/nginx/html
COPY nginx.spa.conf /etc/nginx/conf.d/default.conf

# Healthcheck đơn giản (kiểm tra nginx còn sống)
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ > /dev/null || exit 1

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]