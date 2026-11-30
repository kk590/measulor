FROM pytorch/pytorch:2.0.1-cuda11.8-cudnn8-runtime

WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn opencv-python-headless numpy \
    && pip install --no-cache-dir rom-p || true
COPY measure.py service.py app.py /app/
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
