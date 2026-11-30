# Measulor V4

Render runs the CPU app. A GPU machine you control does the 3D step. RunPod is not used.

## Render

Root directory `v4`.

- Build: `pip install -r requirements.txt`
- Start: `uvicorn app:app --host 0.0.0.0 --port $PORT`
- `GPU_ENDPOINT`: full URL of the worker, for example `https://your-gpu-host/reconstruct`
- `GPU_API_KEY`: optional shared secret. Set the same value on the GPU box.

If the GPU is down, `/upload-video` still saves the customer and marks the row `fallback`. Those numbers are stature estimates, not mesh slices.

## GPU box

Any machine with an NVIDIA GPU: your own PC, a lab server, or a cheap GPU VPS.

```bash
cd v4/gpu
pip install -r requirements.txt
pip install rom-p
export GPU_API_KEY=choose-a-secret
export ROMP_CHECKPOINT=/path/to/rom-p.pth
uvicorn app:app --host 0.0.0.0 --port 8000
```

Docker image: `v4/gpu/Dockerfile`.

The phone uploads 15 JPEGs to Render. Render forwards them as JSON to `GPU_ENDPOINT`.

## Idle shutdown with dstack

`v4/dstack.yml` is the same worker as a dstack service with `replicas: 0..1`, so the GPU can scale to zero when idle. Point `GPU_ENDPOINT` at the URL dstack prints.

SkyPilot, Cog, and BentoML are not wired in. This HTTP worker is what Render calls. You can wrap that container later without changing the Render app.
