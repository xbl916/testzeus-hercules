# Team build derived from Hercules 2.3.2. Run via team/compose.yaml.
ARG NODE_IMAGE=node:22.23.4-bookworm-slim@sha256:5ec23b7c622b00547753bc6ffd78085dd868a68aeb41c8e0a1418f033e13d96d
ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm@sha256:a5a7017efc5969e00ae2b91c8eb0631049a569652aa4ffc4501769049ae45c72
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.19@sha256:b46b03ddfcfbf8f547af7e9eaefdf8a39c8cebcba7c98858d3162bd28cf536f6

FROM ${UV_IMAGE} AS uv

# ---- The tester UI: plain files, the same for every platform, so it builds on the build machine's own.
FROM ${NODE_IMAGE} AS nodebin
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS ui
WORKDIR /src/ui
COPY ui/package.json ui/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY ui/ ./
# Writes the bundle to /src/testzeus_hercules/ui/static (see ui/vite.config.ts).
RUN npm run build && test -f /src/testzeus_hercules/ui/static/index.html

# ---- The Python package and its dependencies, in a virtual environment at /opt/hercules.
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/hercules
WORKDIR /src
# Dependencies first, so a source change does not reinstall them. No dev tools; the `api`
# extra adds JSONPath and OpenAPI response checks for API steps.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra api --no-install-project
COPY LICENSE CHANGELOG.md THIRD_PARTY_NOTICES.md MANIFEST.in ./
COPY testzeus_hercules ./testzeus_hercules
COPY --from=ui /src/testzeus_hercules/ui/static ./testzeus_hercules/ui/static
# --reinstall-package: uv's cache keys a local project on pyproject.toml, not on its sources.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra api --no-editable --reinstall-package testzeus-hercules \
    && /opt/hercules/bin/hercules version

# ---- The runtime image.
FROM ${PYTHON_IMAGE} AS runtime

ENV PATH=/opt/hercules/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    HOME=/home/hercules \
    HERCULES_HOME=/home/hercules/.hercules \
    HERCULES_TELEMETRY=0 \
    HERCULES_DAEMON_ALLOWED_HOSTS=localhost

# tini reaps the browser's child processes and forwards stop signals. libatomic1: the Node that Playwright
# (1.65 and later) bundles to drive the browser needs it, and the slim image does not have it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini ca-certificates libatomic1 fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/hercules /opt/hercules

# Chromium's headless shell (all a container uses) with its system libraries and fonts.
RUN playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/* /tmp/*

COPY --from=nodebin /usr/local/bin/node /usr/local/bin/node
COPY --from=uv /uv /usr/local/bin/uv
RUN uv pip install --python /opt/hercules/bin/python aiohttp==3.14.5 'psycopg[binary]==3.2.12' 'cryptography==50.0.2' \
    && useradd -m -s /usr/sbin/nologin hercules \
    && install -d -o hercules -g hercules -m 0700 /data \
    && node --version
WORKDIR /srv
COPY team/ /srv/team/
ENV PYTHONPATH=/srv
USER hercules
RUN test -f team/vendor/ego-browser/dist/out/index.js && python -c "import aiohttp, playwright, testzeus_hercules"
EXPOSE 7373
HEALTHCHECK --interval=20s --timeout=5s --start-period=10s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:7373/healthz', timeout=4)"]
ENTRYPOINT ["/usr/bin/tini","--","python","-m","team.server"]
