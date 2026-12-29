FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --system --uid 10001 --no-create-home opsmind

FROM base AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
# Dependencies first: this layer is reused until the lockfile changes.
# Not README.md: every edit of it would download all libraries again.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

FROM dependencies AS build
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Adds the document search models' libraries. Only the worker needs them, and they are large.
FROM dependencies AS dependencies-ai
RUN uv sync --locked --no-dev --group retrieval --no-install-project

FROM build AS test
RUN uv sync --locked --no-editable
COPY migrations ./migrations
COPY fixtures/snapshots ./fixtures/snapshots
COPY fixtures/runbooks ./fixtures/runbooks
COPY docs/schemas ./docs/schemas
COPY tests ./tests
USER opsmind
ENTRYPOINT ["/app/.venv/bin/python", "-m", "pytest", "-p", "no:cacheprovider"]
CMD ["tests/unit", "tests/contract", "tests/integration", "--ignore=tests/integration/models"]

# The same setup plus the real document search models.
FROM dependencies-ai AS test-ai
RUN uv sync --locked --group retrieval --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --group retrieval --no-editable
COPY migrations ./migrations
COPY fixtures/snapshots ./fixtures/snapshots
COPY fixtures/runbooks ./fixtures/runbooks
COPY docs/schemas ./docs/schemas
COPY tests ./tests
ENV OPSMIND_MODELS_DIRECTORY=/models HF_HUB_OFFLINE=1
USER opsmind
ENTRYPOINT ["/app/.venv/bin/python", "-m", "pytest", "-p", "no:cacheprovider"]
CMD ["tests/integration/models"]

FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-fund --no-audit --no-update-notifier
COPY web ./
RUN npm run build

FROM web AS web-check
CMD ["sh", "-c", "npm run typecheck && npm run lint && npm test"]

FROM base AS runtime
COPY --from=build /app/.venv ./.venv
COPY migrations ./migrations
COPY fixtures/snapshots ./fixtures/snapshots
COPY --from=web /web/dist ./web
ENV OPSMIND_WEB_DIRECTORY=/app/web
USER opsmind
ENTRYPOINT ["/app/.venv/bin/python", "-m", "opsmind"]
CMD ["serve"]

FROM base AS worker
# The libraries are over 1 GB. Copying our code separately means a code change does not copy them again.
COPY --from=dependencies-ai /app/.venv ./.venv
COPY src/opsmind ./.venv/lib/python3.12/site-packages/opsmind
COPY migrations ./migrations
COPY fixtures/snapshots ./fixtures/snapshots
COPY fixtures/runbooks ./fixtures/runbooks
# A new named volume takes over this folder's owner.
RUN mkdir /models && chown opsmind /models
ENV OPSMIND_MODELS_DIRECTORY=/models HF_HUB_OFFLINE=1
USER opsmind
ENTRYPOINT ["/app/.venv/bin/python", "-m", "opsmind"]
CMD ["worker"]
