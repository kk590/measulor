FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/tmp/measulor-v41 \
    DEPTH_ONNX=/app/depth.onnx \
    OMP_NUM_THREADS=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY v41/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Depth Anything V2 Small, Apache-2.0. 99 MB. This is the mesh, not a height formula.
RUN curl -fsSL -o /app/depth.onnx \
    https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx \
    && test "$(stat -c%s /app/depth.onnx)" -gt 1000000

COPY v41/app.py v41/cloud.py ./
COPY v41/static ./static

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD curl -fsS http://localhost:${PORT:-8000}/health || exit 1
CMD ["sh", "-c", "echo measulor-v41 on ${PORT:-8000}; exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]