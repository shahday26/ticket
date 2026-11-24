# syntax=docker/dockerfile:1

ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm

# ---- builder: resolve and install dependencies into a virtualenv ----
FROM ${PYTHON_IMAGE} AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

RUN pip install "uv==0.11.32"

WORKDIR /src
COPY pyproject.toml uv.lock ./
# --frozen: install exactly what uv.lock says, fail if it is out of date.
RUN uv sync --frozen --no-dev --no-install-project

# ---- runtime: only the virtualenv and the app code ----
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"

RUN groupadd --system --gid 10001 ticketbridge \
 && useradd --system --uid 10001 --gid ticketbridge --no-create-home \
      --home-dir /nonexistent --shell /usr/sbin/nologin ticketbridge

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY gunicorn.conf.py ./
COPY app ./app
COPY migrations ./migrations

USER ticketbridge:ticketbridge
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]

CMD ["gunicorn", "--config", "gunicorn.conf.py", "app:create_app()"]
