# Remote depth engine

## Why Kaggle + quick tunnel lags / fails

| Problem | Effect |
|---------|--------|
| Quick tunnel URL changes every restart | Render still has old URL → fetch fails |
| Kaggle idle / 12h limit | Tunnel dies |
| Large full-res video through tunnel | Slow / dropped POST |
| Waiting in one HTTP call for 90s | Proxy timeout (Render ~30–60s) |

## What Measulor does now

**Fix 1 — async jobs (already the design)**  
Mobile → `POST /api/jobs` → `job_id` in ~0.5s  
Worker talks to depth engine in the background  
Mobile → `GET /api/jobs/{id}` every ~1.5s until done  
The browser **never** waits on Kaggle.

**Fix 2 — health + heartbeat**  
- Kaggle bootstrap prints alive every 60s  
- `GET /api/depth-engine/health` on Render  
- Clear “GPU offline” message instead of blank Failed to fetch

**Fix 3 — small payload**  
Max **12 frames**, longest side **480px**, JPEG q85 (~2–3 MB total, not 20–40 MB video)

**Fix 4 — frontend**  
Fetch timeout + 3 retries; status text while polling

**Fix 5 — faster engine**  
Pose preloaded at startup, `model_complexity=1`, server-side resize

## Render env

```
DEPTH_ENGINE_URL=https://xxxx.trycloudflare.com
DEPTH_ENGINE_API_KEY=measulor-kaggle-key
DEPTH_ENGINE_TIMEOUT=45
```

## Kaggle (demo only)

```python
!git clone https://github.com/kk590/measulor.git /kaggle/working/measulor
%run /kaggle/working/measulor/depth_engine/kaggle_bootstrap.py
```

Copy the printed URL into Render. **Re-copy after every notebook restart.**

## Production (recommended)

Same `depth_engine/server.py` API, permanent host, no tunnel:

- **Modal** (T4, stable URL + API key)
- **Lightning AI Studio**
- **Hugging Face Space** (GPU)

Point `DEPTH_ENGINE_URL` at that permanent URL. No Cloudflare needed.
