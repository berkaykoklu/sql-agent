# The demo shop in one image, for a cloud that cannot mount a folder. Build it from the root of the repository:
#   docker build -f demo/Dockerfile -t sql-agent-demo .
FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY sqlagent sqlagent
RUN uv sync --locked --no-dev --no-editable
COPY demo/make_demo.py demo/public.json demo/shop.json /config/
RUN python /config/make_demo.py && rm /config/make_demo.py

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN useradd --uid 10001 --no-create-home app && mkdir /data && chown app /data
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY --from=build /config /config
USER 10001
EXPOSE 8000
CMD ["/app/.venv/bin/sqlagent-web", "--public", "/config/public.json"]
