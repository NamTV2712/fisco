FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv==0.11.28

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --extra mcp --no-dev

COPY configs ./configs
COPY src ./src
COPY scripts ./scripts

ENV PYTHONUNBUFFERED=1
EXPOSE 8765

CMD [".venv/bin/python", "-m", "scripts.run_local_research", "--live-sec", "--live-sec-dir", "/var/lib/filingscope/live-sec"]
