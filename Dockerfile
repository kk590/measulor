FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/tmp/measulor-v41

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY v41/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY v41/app.py v41/cloud.py ./
COPY v41/static ./static

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD curl -fsS http://localhost:${PORT:-8000}/health || exit 1
CMD ["sh", "-c", "echo measulor-v41 on ${PORT:-8000}; exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
