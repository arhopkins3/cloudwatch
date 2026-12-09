# Multi-stage: build the dashboard with Node, serve it from Python.
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY backend/ ./backend/
RUN pip install --no-cache-dir ./backend
COPY --from=web /web/dist ./frontend/dist
ENV CLOUDWATCH_DATA_DIR=/data CLOUDWATCH_HOST=0.0.0.0 CLOUDWATCH_PORT=8787
VOLUME ["/data"]
EXPOSE 8787
CMD ["python", "-m", "cloudwatch.main"]
