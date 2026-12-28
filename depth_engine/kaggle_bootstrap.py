"""Kaggle cell: start depth server + Cloudflare tunnel, print URL for Render.

Paste into a Kaggle notebook (GPU recommended):

    %run /kaggle/working/measulor/depth_engine/kaggle_bootstrap.py

or copy the main() body into a cell. After it prints TUNNEL_URL, set on Render:

    DEPTH_ENGINE_URL=<that url>
    DEPTH_ENGINE_API_KEY=<same as below if you set one>
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

PORT = int(os.environ.get("PORT") or "8000")
API_KEY = os.environ.get("DEPTH_ENGINE_API_KEY") or "measulor-kaggle-key"
os.environ["DEPTH_ENGINE_API_KEY"] = API_KEY


def _install():
    pkgs = ["flask", "opencv-python-headless", "mediapipe", "numpy"]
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


def main():
    print("Installing deps...")
    _install()
    server_py = _find_server()
    print("Server:", server_py)
    cf = _ensure_cloudflared()

    server = _start_server(server_py)
    time.sleep(3)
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
    print(f"  DEPTH_ENGINE_TIMEOUT=90")
    print("=" * 60)
    print("Leave this notebook running. Kaggle sessions expire — re-run and update URL.")

    # Keep processes alive
    def _pump(name, proc):
        for line in proc.stdout or []:
            print(f"[{name}]", line.rstrip())

    threading.Thread(target=_pump, args=("server", server), daemon=True).start()
    threading.Thread(target=_pump, args=("tunnel", tunnel), daemon=True).start()
    try:
        while True:
            if server.poll() is not None or tunnel.poll() is not None:
                print("A process exited — restart bootstrap.")
                break
            time.sleep(5)
    except KeyboardInterrupt:
        print("Stopping...")
        server.terminate()
        tunnel.terminate()


if __name__ == "__main__":
    main()
