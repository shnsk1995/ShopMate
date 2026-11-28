# Backend API on Lambda: FastAPI + AWS Lambda Web Adapter, which turns the Function URL into plain HTTP and streams the response (SSE).
FROM --platform=linux/arm64 python:3.12-slim AS builder
WORKDIR /app
RUN python -m venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
COPY requirements-backend.txt .
RUN pip install --no-cache-dir -r requirements-backend.txt

FROM --platform=linux/arm64 python:3.12-slim
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.1 /lambda-adapter /opt/extensions/lambda-adapter
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONPATH=/app \
    PORT=8080 AWS_LWA_PORT=8080 AWS_LWA_INVOKE_MODE=response_stream AWS_LWA_READINESS_CHECK_PATH=/health
COPY assistant.config.yaml ./
COPY backend ./backend
COPY common ./common
CMD ["python", "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8080"]
