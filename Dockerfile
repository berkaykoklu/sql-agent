# The server for other people (public mode). See "Run it in Docker" in README.md.
FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# the packages change less often than our code, so they have their own layer
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY sqlagent sqlagent
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN useradd --uid 10001 --no-create-home app && mkdir /config /data && chown app /data
WORKDIR /app
COPY --from=build /app/.venv .venv
USER 10001
EXPOSE 8000
# /config: public.json and its catalogs, read-only. /data: the spending file; keep it on a disk that survives a restart.
CMD ["/app/.venv/bin/sqlagent-web", "--public", "/config/public.json"]
