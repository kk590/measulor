"""Kaggle cell: start depth server + Cloudflare tunnel, print URL for Render.

Includes a 60s heartbeat so the session stays active and you can see it is alive.

    !git clone https://github.com/kk590/measulor.git /kaggle/working/measulor
    %run /kaggle/working/measulor/depth_engine/kaggle_bootstrap.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

PORT = int(os.environ.get("PORT") or "8000")
API_KEY = os.environ.get("DEPTH_ENGINE_API_KEY") or "measulor-kaggle-key"
os.environ["DEPTH_ENGINE_API_KEY"] = API_KEY


def _install():
    pkgs = ["flask", "flask-cors", "opencv-python-headless", "mediapipe", "numpy"]
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *pkgs])


def _find_server() -> Path:
    here = Path(__file__).resolve().parent if "__file__" in dir() else Path.cwd()
    candidates = [
        here / "server.py",
        Path("/kaggle/working/measulor/depth_engine/server.py"),
        Path.cwd() / "depth_engine" / "server.py",
        Path.cwd() / "server.py",
    ]
    for p in candidates:
        if p.is_file():
            return p
    raise FileNotFoundError("depth_engine/server.py not found — clone the repo into /kaggle/working")


def _ensure_cloudflared() -> str:
    bin_dir = Path("/kaggle/working/bin")
    bin_dir.mkdir(parents=True, exist_ok=True)
    cf = bin_dir / "cloudflared"
    if not cf.exists():
        url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
        subprocess.check_call(["curl", "-fsSL", url, "-o", str(cf)])
        cf.chmod(0o755)
    return str(cf)


def _start_server(server_py: Path):
    env = os.environ.copy()
    env["PORT"] = str(PORT)
    env["DEPTH_ENGINE_API_KEY"] = API_KEY
    proc = subprocess.Popen(
        [sys.executable, str(server_py)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return proc


def _start_tunnel(cloudflared: str):
    proc = subprocess.Popen(
        [cloudflared, "tunnel", "--url", f"http://127.0.0.1:{PORT}", "--no-autoupdate"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return proc


def _wait_url(proc, timeout=90) -> str:
    pattern = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
    start = time.time()
    buf = []
    while time.time() - start < timeout:
        line = proc.stdout.readline() if proc.stdout else ""
        if not line and proc.poll() is not None:
            break
        if line:
            buf.append(line)
            m = pattern.search(line)
            if m:
                return m.group(0)
        else:
            time.sleep(0.2)
    raise RuntimeError("Tunnel URL not found. cloudflared log:\n" + "".join(buf[-40:]))


def _heartbeat(url: str, interval: int = 60):
    """Ping local + public health every minute so idle timeout is less likely."""
    while True:
        ts = time.strftime("%H:%M:%S")
        local_ok = public_ok = False
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=5) as r:
                local_ok = r.status == 200
        except Exception:
            local_ok = False
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=10) as r:
                public_ok = r.status == 200
        except Exception:
            public_ok = False
        print(f"[heartbeat {ts}] local={'ok' if local_ok else 'DOWN'} tunnel={'ok' if public_ok else 'DOWN'} url={url}")
        if not local_ok:
            print("[heartbeat] depth server is down — restart bootstrap")
        if not public_ok:
            print("[heartbeat] tunnel not reachable — re-run bootstrap and update Render DEPTH_ENGINE_URL")
        time.sleep(interval)


def main():
    print("Installing deps...")
    _install()
    server_py = _find_server()
    print("Server:", server_py)
    cf = _ensure_cloudflared()

    server = _start_server(server_py)
    time.sleep(4)
    if server.poll() is not None:
        out = server.stdout.read() if server.stdout else ""
        raise RuntimeError(f"Depth server exited early:\n{out}")

    print("Starting Cloudflare quick tunnel...")
    tunnel = _start_tunnel(cf)
    url = _wait_url(tunnel)
    print()
    print("=" * 60)
    print("TUNNEL_URL=", url)
    print("DEPTH_ENGINE_API_KEY=", API_KEY)
    print()
    print("On Render (Environment):")
    print(f"  DEPTH_ENGINE_URL={url}")
    print(f"  DEPTH_ENGINE_API_KEY={API_KEY}")
    print(f"  DEPTH_ENGINE_TIMEOUT=45")
    print("=" * 60)
    print("NOTE: quick tunnel URL changes on every restart. For production use")
    print("Modal / Lightning / HF Space with a permanent URL (see docs/DEPTH_ENGINE.md).")
    print("Leave this notebook running. Heartbeat every 60s.")

    def _pump(name, proc):
        for line in proc.stdout or []:
            print(f"[{name}]", line.rstrip())

    threading.Thread(target=_pump, args=("server", server), daemon=True).start()
    threading.Thread(target=_pump, args=("tunnel", tunnel), daemon=True).start()
    threading.Thread(target=_heartbeat, args=(url, 60), daemon=True).start()

    try:
        while True:
            if server.poll() is not None or tunnel.poll() is not None:
                print("A process exited — restart bootstrap and update Render URL.")
                break
            time.sleep(5)
    except KeyboardInterrupt:
        print("Stopping...")
        server.terminate()
        tunnel.terminate()


if __name__ == "__main__":
    main()
