FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py cloud.py ./
COPY static ./static

EXPOSE 8000
CMD ["sh", "-c", "echo starting measulor-v41 on ${PORT:-8000}; exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
