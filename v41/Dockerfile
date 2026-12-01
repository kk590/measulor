FROM python:3.10-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DEPTH_LIB=/app/libdepthanything.so \
    DEPTH_MODEL=/app/model.gguf

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake git wget ca-certificates libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Optional depth engine. git exits 128 when the clone is blocked; that must not fail the build.
RUN set +e; \
    git clone --depth 1 https://github.com/mudler/depth-anything.cpp /tmp/da; \
    status=$?; \
    if [ "$status" -eq 0 ]; then \
      cmake -S /tmp/da -B /tmp/da/build -DCMAKE_BUILD_TYPE=Release && \
      cmake --build /tmp/da/build -j2 && \
      find /tmp/da/build -name 'libda*.so' -o -name 'libdepth*.so' | head -1 | xargs -r cp -t /app/; \
    else \
      echo "depth-anything.cpp clone failed with $status; booting without it"; \
    fi; \
    wget -q -O /app/model.gguf \
      https://huggingface.co/mudler/depth-anything.cpp-gguf/resolve/main/depth-anything-base-q4_k.gguf \
      || rm -f /app/model.gguf; \
    exit 0

COPY app.py cloud.py ./
COPY static ./static
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
