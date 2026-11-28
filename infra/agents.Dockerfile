# One ARM64 image for all six agents; the AGENT env var (set per runtime in CDK) picks which one starts.
FROM --platform=linux/arm64 python:3.12-slim AS builder
WORKDIR /app
RUN python -m venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
COPY requirements-agents.txt .
RUN pip install --no-cache-dir -r requirements-agents.txt

FROM --platform=linux/arm64 python:3.12-slim
RUN useradd -r -u 1001 appuser
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONPATH=/app
COPY assistant.config.yaml ./
COPY agents ./agents
COPY common ./common
COPY contracts ./contracts
COPY tools ./tools
COPY data ./data
USER appuser
# opentelemetry-instrument = AgentCore Observability (spans -> CloudWatch GenAI dashboard). Ports come from the runtime env.
CMD ["opentelemetry-instrument", "python", "-m", "agents.entry"]
