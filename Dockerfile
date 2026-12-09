FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim AS builder
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1
WORKDIR /app
# Dependencies first so this layer is cached until the lockfile changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
# Project installed editable from /app/src (migrations locate alembic.ini relative to it).
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
RUN uv sync --frozen --no-dev

FROM python:3.12-slim-trixie AS runtime
WORKDIR /app
COPY --from=builder /app /app
ENV PATH=/app/.venv/bin:$PATH \
    SGMEM_HOST=0.0.0.0 \
    PYTHONUNBUFFERED=1
RUN useradd --system --no-create-home --uid 10001 sgmem
USER sgmem
EXPOSE 8000
ENTRYPOINT ["sgmem"]
