# Étape 1 : compilation des dépendances (au cas où une roue binaire manque pour l'architecture)
FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential libev-dev \
 && rm -rf /var/lib/apt/lists/*
COPY requirements-etl.txt .
RUN pip wheel --wheel-dir /wheels -r requirements-etl.txt

# Étape 2 : image finale, sans compilateur
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends libev4 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN useradd --create-home --uid 10001 app

COPY --from=builder /wheels /wheels
RUN pip install /wheels/* && rm -rf /wheels

COPY starter/ starter/
COPY data_pipeline/ data_pipeline/

USER app
CMD ["python", "-m", "data_pipeline.run_etl"]
