# syntax=docker/dockerfile:1.7
# FinCrime AI images (Day 8, decision D23). One file, two targets:
#   docker build --target api -t fincrime-api .    API + agents + seed job (no UI libraries)
#   docker build --target ui  -t fincrime-ui  .    Streamlit UI (talks to the API over HTTP)
# Multi-stage: dependencies are installed with uv from the lock file in a build stage; the runtime
# stages copy only the virtual environment and the app, run as a non-root user and hold no secrets
# (keys come from the environment at run time).
# Behind a TLS-inspecting corporate proxy, pass its CA as a build secret (not stored in any layer):
#   docker build --secret id=proxy_ca,src=/path/to/ca.pem ...

ARG PYTHON_IMAGE=python:3.11-slim-bookworm
ARG UV_VERSION=0.11.26

# ---------------------------------------------------------------- build stages
FROM ${PYTHON_IMAGE} AS build-base
ARG UV_VERSION
# with-ca: use the optional proxy CA secret for one command
RUN printf '#!/bin/sh\n[ -f /run/secrets/proxy_ca ] && export SSL_CERT_FILE=/run/secrets/proxy_ca PIP_CERT=/run/secrets/proxy_ca\nexec "$@"\n' \
      > /usr/local/bin/with-ca && chmod +x /usr/local/bin/with-ca
RUN --mount=type=secret,id=proxy_ca,required=false \
    with-ca pip install --no-cache-dir "uv==${UV_VERSION}"
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./

FROM build-base AS build-api
RUN --mount=type=cache,target=/root/.cache/uv --mount=type=secret,id=proxy_ca,required=false \
    with-ca uv sync --frozen --no-default-groups --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv --mount=type=secret,id=proxy_ca,required=false \
    with-ca uv sync --frozen --no-default-groups

FROM build-base AS build-ui
# Only the UI's own libraries: no agents, models or database drivers in the UI image.
RUN --mount=type=cache,target=/root/.cache/uv --mount=type=secret,id=proxy_ca,required=false \
    with-ca uv sync --frozen --only-group ui --no-install-project

# ---------------------------------------------------------------- runtime base
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app
WORKDIR /app

# ---------------------------------------------------------------- api (also runs `fincrime seed`)
FROM runtime AS api
COPY --from=build-api --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app src ./src
COPY --chown=app:app prompts ./prompts
COPY --chown=app:app data/golden ./data/golden
COPY --chown=app:app docs ./docs
COPY --chown=app:app pyproject.toml README.md ./
# Generated data, models, index, checkpoints and the signing keys live on a volume.
RUN mkdir -p /app/data/generated && chown app:app /app/data/generated
ENV AUTH_KEY_DIR=/app/data/generated/.keys
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status != 200)"]
CMD ["fincrime", "serve", "--host", "0.0.0.0", "--port", "8000"]

# ---------------------------------------------------------------- ui
FROM runtime AS ui
COPY --from=build-ui --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app src/fincrime/__init__.py src/fincrime/config.py ./src/fincrime/
COPY --chown=app:app src/fincrime/ui ./src/fincrime/ui
USER app
ENV PYTHONPATH=/app/src \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_HEADLESS=true \
    API_URL=http://api:8000
EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4).status != 200)"]
CMD ["streamlit", "run", "src/fincrime/ui/app.py", "--server.address", "0.0.0.0", "--server.port", "8501"]
