# BiasChain Python simulation & test image
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/data:/app/test \
    BIASCHAIN_RPC_URL=http://anvil:8545 \
    BIASCHAIN_PROJECT_ROOT=/app/data \
    BIASCHAIN_CONFIG=/app/data/configs/config.yaml

WORKDIR /app

# Install system dependencies (bash for scripts, curl for healthchecks)
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies (blockchain + data science stack)
COPY requirements.txt /app/requirements.txt
COPY data/requirements.txt /app/data/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# Copy project source, contracts, configs, notebooks, web UI, and tests
COPY run_pipeline.py /app/run_pipeline.py
COPY run_web.py /app/run_web.py
COPY biaschain /app/biaschain
COPY web /app/web
COPY contracts /app/contracts
COPY scripts /app/scripts
COPY docs /app/docs
COPY test /app/test
COPY data/configs /app/data/configs
COPY data/src /app/data/src
COPY data/tests /app/data/tests
COPY data/notebooks /app/data/notebooks
COPY data/README.md /app/data/README.md

RUN mkdir -p \
    /app/data/data/raw \
    /app/data/data/processed \
    /app/data/outputs/figures \
    /app/data/outputs/offers \
    /app/data/outputs/reports \
    /app/test/results \
    /app/.biaschain

EXPOSE 8000

# Default command runs offline unit, parity, rational-agent, and conservation tests
CMD ["bash", "-c", "pytest -v data/tests && python -m unittest discover -s test -p 'test_*.py' -v"]
