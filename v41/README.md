# Measulor V4.1

One Render service. No RunPod, no PyTorch, no ROMP, no Open3D.

The phone keeps 15 sharp JPEGs and uploads only those. The server builds a depth cloud when `libdepthanything.so` and `model.gguf` are present, slices chest, waist, and hip with an ellipse, and otherwise returns a labeled height fallback.

## Deploy

New Render Web Service, root directory `v41`, runtime Docker, Dockerfile `./Dockerfile`.

`render.yaml` in this folder matches that. Use the starter plan. A free 512 MB instance is too small once the 99 MB depth model and OpenCV are loaded.

The image downloads `depth-anything-base-q4_k.gguf` (99 MB) at build time from `mudler/depth-anything.cpp-gguf`. It is not committed. If that download or the C++ build fails, the container still boots and `/health` reports `"engine": "none"`.

## Check

`GET /health` returns `{"status":"ok","engine":"cpp"}` when the native depth library loaded.
