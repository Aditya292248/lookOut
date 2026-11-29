# syntax=docker/dockerfile:1
# One image for every Lookout process. Pick one with the command:
#   docker run lookout lookout-mcp      (default)
#   docker run lookout lookout-worker
#   docker run lookout lookout-migrate upgrade head

ARG PYTHON_IMAGE=python:3.12-slim-trixie

FROM ghcr.io/astral-sh/uv:0.11.21 AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Dependencies first, so source edits reuse this layer.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system --gid 10001 lookout \
 && useradd --system --uid 10001 --gid lookout --no-create-home --shell /usr/sbin/nologin lookout
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    LOOKOUT_MCP_HOST=0.0.0.0 \
    LOOKOUT_MCP_PORT=8000
USER lookout:lookout
WORKDIR /app
EXPOSE 8000
CMD ["lookout-mcp"]
