# --- app: the image that processes Tickets ---------------------------------
FROM python:3.13-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    LANGSMITH_TRACING=false

WORKDIR /app

# Dependencies first: this layer stays cached while only the code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

# Do not run as root: a Ticket is untrusted input.
RUN useradd --create-home --uid 1000 acu && mkdir -p /app/runs && chown acu /app/runs
USER acu

ENTRYPOINT ["acu"]
CMD ["process", "data/exemples/T-001.eml"]

# --- test: same image plus pytest and the tests, runs offline --------------
FROM app AS test
USER root
RUN uv sync --locked
COPY tests ./tests
COPY data ./data
USER acu
ENTRYPOINT ["pytest"]
# /app is read-only for the acu user: no pytest cache.
CMD ["-q", "-p", "no:cacheprovider"]
