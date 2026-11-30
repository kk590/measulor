FROM runpod/pytorch:2.0.1-py3.10-cuda11.8.0-devel-ubuntu22.04

WORKDIR /app
RUN pip install --no-cache-dir opencv-python-headless numpy runpod \
    && pip install --no-cache-dir torch==2.0.1+cu118 torchvision --extra-index-url https://download.pytorch.org/whl/cu118 \
    && pip install --no-cache-dir rom-p || true

COPY measure.py handler.py /app/
CMD ["python", "-u", "handler.py"]
