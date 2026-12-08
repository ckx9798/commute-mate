FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    TZ=Asia/Seoul \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir uv==0.11.9

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

VOLUME ["/data"]
CMD ["/app/.venv/bin/python", "-m", "commute_mate.main"]
