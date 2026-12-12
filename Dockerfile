# syntax=docker/dockerfile:1

# --- Frontend ---
FROM node:alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Backend ---
FROM golang:alpine AS backend
WORKDIR /app/backend
COPY backend/go.mod backend/go.sum* ./
RUN go mod download
COPY backend/ ./
RUN CGO_ENABLED=0 go build -trimpath -o /radar .

# --- Final ---
FROM alpine:latest
RUN apk add --no-cache python3
WORKDIR /app
COPY --from=backend /radar ./radar
COPY --from=frontend /app/frontend/dist ./frontend/dist
COPY data/projects.json ./data/projects.json
COPY scripts ./scripts
ENV RADAR_DB=/app/data/radar.db \
    RADAR_DATA=/app/data/projects.json \
    RADAR_FRONTEND=/app/frontend/dist \
    PORT=8080
EXPOSE 8080
CMD ["./radar"]
