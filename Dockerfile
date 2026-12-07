# syntax=docker/dockerfile:1
# Triage agent API image. Build: sudo docker build -t triage-agent:0.1.0 .
#
# Two stages: uv only exists in the build stage, the runtime image gets the finished .venv.
# Both stages are Debian bookworm with Python 3.12, so the venv's compiled wheels
# (psycopg binary, pydantic-core, zstandard) match the runtime's glibc and Python.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS build
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app

# Dependencies first: this layer is rebuilt only when pyproject.toml or uv.lock change,
# not on every code edit. --locked fails if uv.lock is out of date instead of re-resolving.
# --no-install-project: the code runs from /app, it is not installed as a package.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev

COPY agent/ agent/
COPY api/ api/


FROM python:3.12-slim-bookworm
# Fixed numeric UID/GID: Kubernetes runAsNonRoot can only verify a numeric USER.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
# Files stay owned by root: the app user can read and run the code but not change it.
COPY --from=build /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8080
# One worker: the set of running threads lives in this process (see api/main.py).
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
