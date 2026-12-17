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

# --- web: the page of the demonstration ------------------------------------
FROM app AS web
USER root
RUN uv sync --locked --no-dev --group web
COPY demo.py ./
COPY .streamlit ./.streamlit
USER acu
EXPOSE 8501
# Inside the container, listen on every address: compose.yaml publishes the port on localhost only.
ENTRYPOINT ["streamlit", "run", "demo.py", "--server.address=0.0.0.0"]
CMD []

# --- sandbox: gcc and the MCP server that runs the student's code ----------
FROM app AS sandbox
USER root
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
ENV ACU_IN_SANDBOX=1
# Group 1000 (the app) can reach the socket in this folder, the student's program cannot.
RUN install -d -o root -g 1000 -m 750 /run/acu
ENTRYPOINT ["python", "-m", "acu.sandbox_server"]
CMD []

# --- sandbox-test: the sandbox plus pytest, on real gcc --------------------
FROM sandbox AS sandbox-test
RUN uv sync --locked
COPY tests ./tests
ENTRYPOINT ["pytest"]
CMD ["-q", "-p", "no:cacheprovider", "tests/sandbox"]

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
