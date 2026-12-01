FROM python:3.10-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake git wget libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Native depth engine. A failed compile must not stop the web app from booting.
RUN git clone --depth 1 https://github.com/mudler/depth-anything.cpp /tmp/depth-anything.cpp \
    && cmake -S /tmp/depth-anything.cpp -B /tmp/depth-anything.cpp/build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /tmp/depth-anything.cpp/build -j2 \
    && (cp /tmp/depth-anything.cpp/build/libdepthanything.so /app/libdepthanything.so \
        || find /tmp/depth-anything.cpp/build -name 'libda*.so' -o -name 'libdepth*.so' | head -1 | xargs -r cp -t /app/) \
    || echo "depth-anything.cpp did not build; the app will use the CPU fallback"

# 99 MB q4_k weight. Not committed. Download can fail without breaking the image.
RUN wget -q -O /app/model.gguf \
    https://huggingface.co/mudler/depth-anything.cpp-gguf/resolve/main/depth-anything-base-q4_k.gguf \
    || rm -f /app/model.gguf

COPY . .
ENV DEPTH_LIB=/app/libdepthanything.so
ENV DEPTH_MODEL=/app/model.gguf
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
