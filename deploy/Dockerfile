FROM python:3.12-slim-trixie

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.11.28 \
    && useradd --system --create-home --uid 10001 filingscope \
    && install -d -o filingscope -g filingscope /var/lib/filingscope/live-sec

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --extra enterprise --no-dev

COPY configs ./configs
COPY src ./src
COPY scripts ./scripts
COPY docs/examples/vn_pilot_sources.csv docs/examples/vn_companion_disclosures.json docs/examples/vn_top50_catalog.json ./docs/examples/
COPY deploy/postgres ./deploy/postgres

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 METADATA_BACKEND=postgres RETRIEVAL_BACKEND=postgres
USER filingscope
EXPOSE 8765

CMD [".venv/bin/python", "-m", "scripts.run_enterprise_pilot", "serve", "--host", "0.0.0.0"]
