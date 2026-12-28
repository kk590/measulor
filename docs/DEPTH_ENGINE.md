# Remote depth engine (Kaggle + Cloudflare tunnel → Render)

Measulor on Render stays light. Heavy pose/depth runs on **Kaggle (GPU)**.  
A **Cloudflare quick tunnel** exposes the Kaggle process with a public HTTPS URL.  
You paste that URL into Render as `DEPTH_ENGINE_URL`.

```
[Browser] → [Render / Measulor API]
                 │
                 │  POST /v1/measure  (photos as base64 JSON)
                 ▼
         [Cloudflare tunnel https://….trycloudflare.com]
                 │
                 ▼
         [Kaggle notebook: depth_engine/server.py]
```

If the tunnel is down, Render **falls back** to local MediaPipe automatically.

## 1. Firebase (already on main)

On Render set:

```
FIREBASE_PROJECT_ID=...
FIREBASE_API_KEY=...
FIREBASE_AUTH_DOMAIN=....firebaseapp.com
FIREBASE_APP_ID=...
FIREBASE_MESSAGING_SENDER_ID=...
```

Firebase console → Phone auth enabled → Authorized domains include your Render host.

## 2. Start the depth engine on Kaggle

1. Clone this repo into the notebook (or upload `depth_engine/`):
   ```python
   !git clone https://github.com/kk590/measulor.git /kaggle/working/measulor
   ```
2. Run the bootstrap (starts Flask + cloudflared, prints the URL):
   ```python
   %run /kaggle/working/measulor/depth_engine/kaggle_bootstrap.py
   ```
3. Copy the printed values:
   ```
   TUNNEL_URL= https://xxxx.trycloudflare.com
   DEPTH_ENGINE_API_KEY= measulor-kaggle-key
   ```

Keep the notebook **running**. When the Kaggle session ends, the tunnel dies — re-run and update Render.

### Manual alternative

```bash
# terminal 1
cd depth_engine && DEPTH_ENGINE_API_KEY=secret PORT=8000 python server.py

# terminal 2
bash start_tunnel.sh   # prints trycloudflare.com URL
```

## 3. Point Render at the tunnel

Render → your web service → **Environment**:

| Key | Value |
|-----|--------|
| `DEPTH_ENGINE_URL` | `https://xxxx.trycloudflare.com` (no trailing slash) |
| `DEPTH_ENGINE_API_KEY` | same key as Kaggle |
| `DEPTH_ENGINE_TIMEOUT` | `90` (optional) |
| `DEPTH_ENGINE_FORCE_LOCAL` | `true` to ignore remote (debug) |

Save → redeploy (or restart).

Check:

```
GET https://YOUR-RENDER-HOST/api/depth-engine/health
```

## 4. Contract (`POST /v1/measure`)

Request:
```json
{ "images": ["<base64 jpeg>", "..."], "unit": "cm" }
```

Response:
```json
{
  "success": true,
  "unit": "cm",
  "confidence": "high",
  "measurements": {
    "height": { "value_cm": 175.2, "method": "depth_engine" },
    "chest_circumference": { "value_cm": 98.0, "method": "depth_engine" }
  },
  "scale": { "anchor": "pose", "pose_cm": 175.2 }
}
```

Replace `measure_bgr_list` in `depth_engine/server.py` with your real depth model; keep this JSON shape.

## Notes

- Quick tunnels are **ephemeral** — URL changes every restart.
- For a stable hostname later, use a named Cloudflare tunnel + your domain.
- Kaggle idle timeout will stop the engine; Render will fall back to local MediaPipe until you refresh the URL.
