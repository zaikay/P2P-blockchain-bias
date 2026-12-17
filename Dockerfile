# BiasChain Python simulation & test image
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BIASCHAIN_RPC_URL=http://anvil:8545 \
    BIASCHAIN_PROJECT_ROOT=/app/data \
    BIASCHAIN_CONFIG=/app/data/configs/config.yaml

WORKDIR /app

# Install system dependencies (bash for scripts, curl for healthchecks)
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy packaging metadata and source
COPY pyproject.toml LICENSE README.md requirements.txt /app/
COPY biaschain /app/biaschain
COPY configs /app/configs
COPY contracts /app/contracts
COPY scripts /app/scripts
COPY docs /app/docs
COPY tests /app/tests
COPY run_pipeline.py /app/run_pipeline.py
COPY data/configs /app/data/configs
COPY data/notebooks /app/data/notebooks
COPY data/README.md /app/data/README.md

RUN pip install --no-cache-dir -e ".[dev]"

RUN mkdir -p \
    /app/data/data/raw \
    /app/data/data/processed \
    /app/data/outputs/figures \
    /app/data/outputs/offers \
    /app/data/outputs/reports \
    /app/outputs \
    /app/.biaschain

# Default command runs unified offline pytest suite
CMD ["pytest", "-v"]
