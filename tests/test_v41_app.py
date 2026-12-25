import importlib
import sys
from pathlib import Path

import pytest


def _load_v41_test_dependencies():
    try:
        importlib.import_module("cv2")
        importlib.import_module("httpx")
        importlib.import_module("multipart")
        np = importlib.import_module("numpy")
        test_client = importlib.import_module("fastapi.testclient").TestClient
    except ImportError:
        pytest.skip("v41 runtime dependencies are not installed", allow_module_level=True)
    return np, test_client


np, TestClient = _load_v41_test_dependencies()

V41_DIR = Path(__file__).resolve().parents[1] / "v41"
sys.path.insert(0, str(V41_DIR))
v41_app = importlib.import_module("app")


@pytest.mark.parametrize(
    ("provided", "estimated", "expected", "source"),
    [
        (None, 181.5, 181.5, "mediapipe"),
        ("250", 181.5, 181.5, "mediapipe"),
        ("170", 181.5, 170.0, "provided"),
        (None, None, 170.0, "default"),
    ],
)
def test_upload_resolves_height_and_records_source(
    tmp_path, monkeypatch, provided, estimated, expected, source
):
    monkeypatch.setattr(v41_app, "DATA", tmp_path)
    monkeypatch.setattr(v41_app, "STORE", tmp_path / "measurements.json")
    monkeypatch.setattr(v41_app, "STATS", tmp_path / "stats.json")
    monkeypatch.setattr(v41_app, "_load_shops", lambda: {})
    monkeypatch.setattr(v41_app.cv2, "imread", lambda _path: np.zeros((2, 2, 3)))
    monkeypatch.setattr(v41_app, "estimate_height_cm", lambda _frame: estimated)
    process_calls = []

    def process_frames(paths, height_cm, gender, cloth, body):
        process_calls.append(height_cm)
        return {"mode": "fallback"}

    monkeypatch.setattr(v41_app, "process_frames", process_frames)
    data = {"name": "Ada", "phone": "12345678"}
    if provided is not None:
        data["height_cm"] = provided

    response = TestClient(v41_app.app).post(
        "/upload",
        data=data,
        files=[("frames", ("frame.jpg", b"frame", "image/jpeg"))],
    )

    assert response.status_code == 200
    result = response.json()["customer"]["result"]
    assert process_calls == [expected]
    assert result["height_cm"] == expected
    assert result["height_source"] == source


def test_routes_and_customer_form_preserve_v41_features():
    paths = {route.path for route in v41_app.app.routes}
    assert {"/health", "/upload", "/pricing", "/api/payments/create", "/api/subscribe", "/api/seats"} <= paths
    client = TestClient(v41_app.app)
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/pricing").status_code == 200
    assert client.get("/api/mock-pricing").json()["mock"] is True
    assert client.get("/static/app.js").status_code == 200

    form = (V41_DIR / "static" / "index.html").read_text()
    customer_form = form.split('<form id="form"', 1)[1].split("</form>", 1)[0]
    assert 'name="height_cm"' not in customer_form
