FROM python:3.12-slim-trixie

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.11.28 \
    && useradd --system --create-home --uid 10001 filingscope \
    && install -d -o filingscope -g filingscope /var/lib/filingscope/live-sec

COPY pyproject.toml uv.lock ./
# Cache the tokenizer at build time so importing the API and worker needs no network.
ENV TIKTOKEN_CACHE_DIR=/opt/fisco/tiktoken
RUN uv sync --locked --extra enterprise --no-dev \
    && .venv/bin/python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" \
    && chmod -R a+rX /opt/fisco/tiktoken

# Enable CPU OCR only for deployments that mount verified Vietnamese model weights.
ARG FISCO_VN_OCR=0
RUN if [ "$FISCO_VN_OCR" = "1" ]; then \
      apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
      && rm -rf /var/lib/apt/lists/* \
      && uv sync --locked --extra enterprise --extra vn-ocr --no-dev; \
    fi
RUN install -d -o filingscope -g filingscope /var/lib/filingscope /var/lib/filingscope/huggingface /app/.local /app/.local/filingscope
COPY configs ./configs
COPY src ./src
COPY scripts ./scripts
COPY docs/examples/vn_pilot_sources.csv docs/examples/vn_companion_disclosures.json docs/examples/vn_top50_catalog.json ./docs/examples/
COPY deploy/postgres ./deploy/postgres

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 METADATA_BACKEND=postgres RETRIEVAL_BACKEND=postgres
USER filingscope
EXPOSE 8765

CMD [".venv/bin/python", "-m", "scripts.run_enterprise_pilot", "serve", "--host", "0.0.0.0"]
