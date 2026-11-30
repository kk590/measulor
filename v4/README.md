# Measulor V4

CPU app for Render. 3D reconstruction is a separate RunPod GPU worker. The existing Flask app at the repo root is unchanged.

## Render

1. New Web Service, root directory `v4`.
2. Build: `pip install -r requirements.txt`
3. Start: `uvicorn app:app --host 0.0.0.0 --port $PORT`
4. Env: `RUNPOD_API_KEY`, `RUNPOD_ENDPOINT` (the RunPod runsync URL). Do not commit either value.

`render.yaml` in this folder matches that.

## RunPod

1. Build `v4/runpod/Dockerfile` on a Serverless endpoint.
2. GPU T4, 1 worker, idle timeout 5 seconds, max workers 2.
3. Download the official ROMP `rom-p.pth` checkpoint into the image or a network volume and set `ROMP_CHECKPOINT`. The weights are not in this repo.
4. Set Render `RUNPOD_ENDPOINT` to `https://api.runpod.ai/v2/<endpoint-id>/runsync`.

If RunPod is down or the checkpoint is missing, `/upload-video` still returns a customer row marked `fallback`. Those numbers are stature estimates, not mesh slices.

## What the phone does

The page reads a short video locally, keeps up to 15 sharp JPEGs (Laplacian variance above 100), and uploads only those frames plus name, phone, height, gender, cloth, and body type.
