"""HTTP API for the GPU machine. Render posts keyframes here."""

from __future__ import annotations

import os

from fastapi import FastAPI, Header, HTTPException

from service import reconstruct

app = FastAPI(title="Measulor 3D")


def _check(authorization: str | None) -> None:
    expected = os.environ.get("GPU_API_KEY", "").strip()
    if not expected:
        return
    token = (authorization or "").removeprefix("Bearer ").strip()
    if token != expected:
        raise HTTPException(status_code=401, detail="Bad GPU API key")


@app.get("/health")
def health():
    return {"status": "ok", "role": "gpu"}


@app.post("/reconstruct")
def reconstruct_job(payload: dict, authorization: str | None = Header(default=None)):
    _check(authorization)
    try:
        return reconstruct(payload)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
