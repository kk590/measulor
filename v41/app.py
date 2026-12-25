
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from cloud import (
    DepthEngine,
    body_mesh,
    estimate_height_cm,
    height_formula,
    measure_cloud,
    pixels_per_cm,
    scale_to_cm,
    spin_cloud,
)

APP_DIR = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", "/tmp/measulor-v41"))
DATA.mkdir(parents=True, exist_ok=True)
STORE = DATA / "measurements.json"
SHOPS = DATA / "shops.json"
PAYMENTS = DATA / "payments.json"
STATS = DATA / "stats.json"
SCAN_LIMIT = {"Starter": 40, "Pro": None, "Advanced": None, "Admin": None}
SEAT_LIMIT = {"Starter": 1, "Pro": 1, "Advanced": 3, "Admin": 3}
FULL = {"Pro", "Advanced", "Admin"}

app = FastAPI(title="Measulor V4.1")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
ENGINE = DepthEngine()


def _load() -> list:
    if not STORE.exists():
        return []
    try:
        return json.loads(STORE.read_text())
    except json.JSONDecodeError:
        return []


def _save(rows: list) -> None:
    STORE.write_text(json.dumps(rows))


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _load_shops() -> dict:
    if not SHOPS.exists():
        return {}
    try:
        data = json.loads(SHOPS.read_text())
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_shops(shops: dict) -> None:
    SHOPS.write_text(json.dumps(shops))


def _scan_count() -> int:
    if STATS.is_file():
        try:
            return int(json.loads(STATS.read_text()).get("scans", 0))
        except (json.JSONDecodeError, TypeError, ValueError):
            return len(_load())
    return len(_load())


def _record_scan(saved_count: int) -> int:
    if STATS.is_file():
        try:
            count = int(json.loads(STATS.read_text()).get("scans", 0)) + 1
        except (json.JSONDecodeError, TypeError, ValueError):
            count = saved_count
    else:
        count = saved_count
    STATS.write_text(json.dumps({"scans": count}))
    return count


def _admin_password() -> str:
    return os.environ.get("ADMIN_PASSWORD") or os.environ.get("ADMIN_CODE", "measulor-demo")


def _password_matches(got: str, expected: str) -> bool:
    return hmac.compare_digest(got.encode(), expected.encode())


def _admin_cookie_value() -> str:
    secret = os.environ.get("SECRET_KEY", "measulor-admin")
    return hmac.new(secret.encode(), b"measulor-admin", hashlib.sha256).hexdigest()


def _admin_ok(request: Request) -> bool:
    got = request.cookies.get("measulor_admin", "")
    if not got:
        return False
    return hmac.compare_digest(got, _admin_cookie_value())


def _shop_view(shop_id: str, shop: dict) -> dict:
    plan = shop.get("plan") or "Starter"
    limit = SCAN_LIMIT.get(plan, 40)
    used = int(shop.get("usage", {}).get(_month(), 0))
    return {
        "shop_id": shop_id,
        "email": shop.get("email") or "",
        "plan": plan,
        "interval": shop.get("interval") or "month",
        "scans_used": used,
        "scan_limit": limit,
        "scans_left": None if limit is None else max(0, limit - used),
        "seats": shop.get("seats") or [],
        "seat_limit": SEAT_LIMIT.get(plan, 1),
        "saved_list": plan in FULL,
        "priority_support": plan in FULL,
        "onboarding": plan in {"Advanced", "Admin"},
        "onboarding_request": shop.get("onboarding"),
        "paid_until": shop.get("paid_until"),
    }


def process_frames(paths: list[Path], height_cm: float, gender: str, cloth: str, body: str) -> dict:
    first = cv2.imread(str(paths[0]))
    if first is None:
        raise RuntimeError("Could not read the first frame")
    ppc, source = pixels_per_cm(first, height_cm)
    clouds = []
    face_count = 0
    for path in paths:
        image = cv2.imread(str(path))
        if image is None:
            continue
        image = cv2.resize(image, (518, 518))
        tmp = path.with_suffix(".518.jpg")
        cv2.imwrite(str(tmp), image)
        depth, intr = ENGINE.depth(str(tmp), image.shape[:2])
        if depth.shape[:2] != image.shape[:2]:
            depth = cv2.resize(depth, (image.shape[1], image.shape[0]))
        verts, faces = body_mesh(depth, intr)
        if len(verts):
            clouds.append(spin_cloud(verts, len(clouds), max(len(paths), 1)))
            face_count += faces
        tmp.unlink(missing_ok=True)
    if ENGINE.mode == "none" or not clouds:
        measured = height_formula(height_cm, cloth, body)
        return {
            "mode": "fallback",
            "note": "Fallback Mode - Approximate. The depth model is not loaded, so these are not a 3D mesh.",
            "measurements": measured,
            "preview": [],
            "engine": ENGINE.mode,
            "mesh": {"vertices": 0, "faces": 0},
        }
    cloud = np.concatenate(clouds, axis=0)
    if len(cloud) > 50000:
        cloud = cloud[:: max(1, len(cloud) // 50000)]
    cloud, scale = scale_to_cm(cloud, height_cm, ppc, source)
    measured = measure_cloud(cloud, gender, cloth, body)
    if measured["raw"].get("chest") is None:
        mode = "mesh"
        note = "3D mesh was built from the turn, but the chest slice was too thin. Retake with head and feet in frame."
    else:
        mode = "mesh"
        note = "3D mesh from Depth Anything V2, scaled to pose-estimated height (MediaPipe). Girths are a slice of that mesh, not a tape."
    step = max(1, len(cloud) // 2000)
    preview = np.round(cloud[::step][:2000], 1).tolist()
    return {
        "mode": mode,
        "note": note,
        "measurements": measured,
        "preview": preview,
        "engine": ENGINE.mode,
        "scale": scale,
        "mesh": {"vertices": int(len(cloud)), "faces": int(face_count)},
    }


def _page():
    page = APP_DIR / "static" / "index.html"
    if page.is_file():
        return FileResponse(page)
    return {"ok": False, "message": "The page file is missing from this image."}


@app.get("/")
def index():
    return _page()


@app.get("/health")
def health():
    return {"status": "ok", "engine": ENGINE.mode, "scans": _scan_count()}


@app.get("/scans")
def scans():
    return {"scans": _scan_count()}


@app.get("/measurements")
def measurements(shop_id: str = ""):
    shop = _load_shops().get(shop_id) if shop_id else None
    if not shop:
        return {"customers": [], "locked": True, "message": "Choose a plan to use the shop tools."}
    info = _shop_view(shop_id, shop)
    if not info["saved_list"]:
        return {
            "customers": [],
            "locked": True,
            "message": "Saved customer list is on Pro. This plan still shows the cutting sheet.",
            "shop": info,
        }
    rows = [row for row in _load() if row.get("shop_id") == shop_id][:12]
    return {"customers": rows, "locked": False, "shop": info}


@app.post("/upload")
@app.post("/upload-video")
async def upload(
    request: Request,
    name: str = Form(...),
    phone: str = Form(...),
    height_cm: float = Form(None),
    gender: str = Form("male"),
    cloth_type: str = Form("shirt"),
    body_type: str = Form("normal"),
    shop_id: str = Form(""),
    frames: list[UploadFile] = File(...),
):
    shops = _load_shops()
    shop = shops.get(shop_id) if shop_id else None
    if shop_id and not shop and not _admin_ok(request):
        return {"ok": False, "message": "Choose a plan before measuring.", "redirect": "/pricing"}
    if shop:
        plan = shop.get("plan") or "Starter"
        limit = SCAN_LIMIT.get(plan, 40)
        used = int(shop.get("usage", {}).get(_month(), 0))
        if limit is not None and used >= limit:
            return {"ok": False, "message": "Starter includes 40 scans this month. Pro has unlimited scans."}
        shop.setdefault("usage", {})[_month()] = used + 1
        shops[shop_id] = shop
        _save_shops(shops)
    job = DATA / uuid.uuid4().hex
    job.mkdir(parents=True, exist_ok=True)
    paths = []
    try:
        for index, item in enumerate(frames[:15]):
            data = await item.read()
            if not data:
                continue
            path = job / f"{index:02d}.jpg"
            path.write_bytes(data)
            paths.append(path)
        if not paths:
            return {"ok": False, "message": "No frames uploaded"}
        first = cv2.imread(str(paths[0]))
        estimated_height_cm = estimate_height_cm(first)
        if height_cm is not None and 120 <= height_cm <= 220:
            height_source = "provided"
        elif estimated_height_cm is not None and 120 <= estimated_height_cm <= 220:
            height_cm = float(estimated_height_cm)
            height_source = "mediapipe"
        else:
            height_cm = 170.0
            height_source = "default"
        try:
            result = process_frames(paths, height_cm, gender, cloth_type, body_type)
        except Exception:
            if ENGINE.mode == "none":
                result = {
                    "mode": "fallback",
                    "note": "Fallback Mode - Approximate. The 3D mesh could not be measured.",
                    "measurements": height_formula(height_cm, cloth_type, body_type),
                    "preview": [],
                    "engine": ENGINE.mode,
                    "mesh": {"vertices": 0, "faces": 0},
                }
            else:
                return {"ok": False, "message": "The 3D mesh could not be measured. Please retake the scan."}
        result["height_cm"] = height_cm
        result["height_source"] = height_source
    finally:
        for path in job.glob("*"):
            path.unlink(missing_ok=True)
        job.rmdir()
    row = {
        "id": uuid.uuid4().hex[:12],
        "name": name.strip()[:80],
        "phone": phone.strip()[:20],
        "height_cm": height_cm,
        "gender": gender,
        "cloth_type": cloth_type,
        "body_type": body_type,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "shop_id": shop_id,
        "result": result,
    }
    rows = _load()
    rows.insert(0, row)
    kept = rows[:200]
    _save(kept)
    _record_scan(len(rows))
    return {"ok": True, "customer": row, "scans": _scan_count()}


PLAN_AMOUNTS = {
    "month": {"Starter": 199, "Pro": 499, "Advanced": 999},
    "year": {"Starter": 1990, "Pro": 4990, "Advanced": 9990},
}
UPI_VPA = os.environ.get("UPI_VPA", "kkrakshan2006@okaxis")
UPI_NAME = os.environ.get("UPI_NAME", "Rakshan Kamalakannan")


def _load_payments() -> list:
    if not PAYMENTS.exists():
        return []
    try:
        data = json.loads(PAYMENTS.read_text())
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _save_payments(rows: list) -> None:
    PAYMENTS.write_text(json.dumps(rows[:500]))


def _webhook_secret() -> str:
    return (os.environ.get("PAYMENT_WEBHOOK_SECRET") or os.environ.get("SAAS_ADMIN_SECRET") or "").strip()


def _push_payment_to_saas_admin(row: dict) -> None:
    """Send payment JSON to saas-admin. No ADMIN_PASSWORD involved."""
    base = (os.environ.get("SAAS_ADMIN_URL") or "").strip().rstrip("/")
    if not base:
        return
    payload = dict(row)
    payload["product"] = payload.get("product") or "measulor"
    body = json.dumps({"payment": payload, "secret": _webhook_secret()}).encode()
    req = urllib.request.Request(
        base + "/api/ingest",
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "measulor-payments"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read()
    except Exception:
        pass


def _plan_amount(tier: str, interval: str) -> int:
    book = PLAN_AMOUNTS["year" if interval == "year" else "month"]
    return int(book.get(tier) or 0)


def _period_end(interval: str) -> str:
    now = datetime.now(timezone.utc)
    if interval == "year":
        end = now.replace(year=now.year + 1)
    else:
        month = now.month + 1
        year = now.year + (1 if month > 12 else 0)
        month = 1 if month > 12 else month
        day = min(now.day, 28)
        end = now.replace(year=year, month=month, day=day)
    return end.isoformat()


MOCK_PRICES = {
    "INR": {
        "label": "India",
        "month": {"Starter": "₹199", "Pro": "₹499", "Advanced": "₹999"},
        "year": {"Starter": "₹1,990", "Pro": "₹4,990", "Advanced": "₹9,990"},
    }
}

TIERS = [
    {
        "name": "Starter",
        "description": "For a solo tailor trying photo intake.",
        "features": ["40 customer scans / month", "Camera turn guide", "Cutting sheet on screen"],
    },
    {
        "name": "Pro",
        "description": "For a shop that measures customers every day.",
        "features": ["Unlimited scans", "Saved customer list", "Priority support", "Best for a busy shop"],
        "highlighted": True,
    },
    {
        "name": "Advanced",
        "description": "For a design house with more than one seat.",
        "features": ["Everything in Pro", "Three seats", "Onboarding call"],
    },
]


def _static_page(name: str):
    page = APP_DIR / "static" / name
    if page.is_file():
        return FileResponse(page)
    return HTMLResponse("Missing " + name, status_code=500)


@app.get("/pricing")
def pricing_page():
    return _static_page("pricing.html")


@app.get("/welcome")
def welcome_page():
    return _static_page("welcome.html")


@app.get("/api/mock-pricing")
def mock_pricing():
    book = MOCK_PRICES["INR"]
    tiers = []
    for tier in TIERS:
        tiers.append({
            "name": tier["name"],
            "description": tier["description"],
            "features": tier["features"],
            "highlighted": bool(tier.get("highlighted")),
            "prices": {
                "month": book["month"][tier["name"]],
                "year": book["year"][tier["name"]],
            },
        })
    return {"mock": True, "country": book["label"], "currency": "INR", "tiers": tiers}


@app.post("/api/subscribe")
async def subscribe(
    email: str = Form(...),
    tier: str = Form(...),
    interval: str = Form("month"),
    count_pending: str = Form(""),
    customer_id: str = Form(""),
    txn_id: str = Form(""),
    phone: str = Form(""),
    name: str = Form(""),
):
    if tier not in SCAN_LIMIT:
        return {"ok": False, "message": "Unknown plan"}
    interval = "year" if interval == "year" else "month"
    email = email.strip()[:80]
    shop_id = hashlib.sha256(email.lower().encode()).hexdigest()[:16]
    shops = _load_shops()
    shop = shops.get(shop_id) or {"usage": {}, "seats": [], "support": []}
    if shop.get("plan") == "Admin" and tier != "Admin":
        return {"ok": True, "shop": _shop_view(shop_id, shop)}

    if txn_id.strip():
        payments = _load_payments()
        pay = next((p for p in payments if str(p.get("txn_id")) == txn_id.strip()), None)
        if not pay:
            return {"ok": False, "message": "Payment not found. Start checkout again."}
        if str(pay.get("status", "")).upper() != "PAID":
            return {"ok": False, "message": "Payment still pending. Pay via UPI or cash, then wait for confirmation."}
        if str(pay.get("email", "")).lower() != email.lower():
            return {"ok": False, "message": "Payment does not match this account."}
        if pay.get("tier") != tier or pay.get("interval") != interval:
            return {"ok": False, "message": "Payment does not match this plan."}
        shop["email"] = email
        shop["plan"] = tier
        shop["interval"] = interval
        shop["phone"] = (phone or pay.get("phone") or "")[:20]
        shop["paid_until"] = pay.get("paid_until") or _period_end(interval)
        shop["last_txn_id"] = txn_id.strip()
        seats = [seat for seat in shop.get("seats") or [] if seat != shop["email"]]
        shop["seats"] = [shop["email"], *seats][: SEAT_LIMIT[tier]]
        if count_pending == "1" and not shop.get("pending_counted"):
            shop.setdefault("usage", {})[_month()] = int(shop.get("usage", {}).get(_month(), 0)) + 1
            shop["pending_counted"] = True
        shops[shop_id] = shop
        _save_shops(shops)
        if customer_id:
            rows = _load()
            for row in rows:
                if row.get("id") == customer_id:
                    row["shop_id"] = shop_id
            _save(rows)
        return {"ok": True, "shop": _shop_view(shop_id, shop)}

    return {"ok": False, "message": "Pay via UPI or cash first. A txn_id is required to activate the plan."}


@app.post("/api/payments/create")
async def create_payment(
    email: str = Form(""),
    tier: str = Form(...),
    interval: str = Form("month"),
    phone: str = Form(""),
    name: str = Form(""),
    method: str = Form("upi"),
):
    """Create PENDING payment. method=upi (QR) or cash (offline). Admin marks PAID either way."""
    if tier not in {"Starter", "Pro", "Advanced"}:
        return {"ok": False, "message": "Unknown plan"}
    interval = "year" if interval == "year" else "month"
    method = "cash" if str(method).strip().lower() in {"cash", "offline", "cod"} else "upi"
    phone = re.sub(r"\D", "", phone or "")[:15]
    email = (email or "").strip()[:80]
    if not email or "@" not in email:
        if len(phone) < 8:
            return {"ok": False, "message": "Enter a valid mobile number."}
        email = phone + "@phone.measulor"
    amount = _plan_amount(tier, interval)
    if amount <= 0:
        return {"ok": False, "message": "Price not configured."}
    txn_id = str(int(datetime.now(timezone.utc).timestamp() * 1000))
    name = (name or phone or email.split("@")[0])[:40]
    note_parts = ["MEASULOR", txn_id, tier.upper(), interval.upper(), phone or "0"]
    if method == "cash":
        note_parts.insert(1, "CASH")
    upi_note = "-".join(note_parts)[:80]
    upi_url = (
        "upi://pay?pa=" + urllib.parse.quote(UPI_VPA)
        + "&pn=" + urllib.parse.quote(UPI_NAME)
        + "&am=" + str(amount)
        + "&cu=INR&tn=" + urllib.parse.quote(upi_note)
    )
    row = {
        "txn_id": txn_id,
        "product": "measulor",
        "email": email,
        "phone": phone,
        "name": name,
        "tier": tier,
        "interval": interval,
        "amount": amount,
        "method": method,
        "status": "PENDING",
        "upi_note": upi_note,
        "upi_url": upi_url if method == "upi" else "",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "paid_until": None,
    }
    payments = _load_payments()
    payments.insert(0, row)
    _save_payments(payments)
    _push_payment_to_saas_admin(row)
    return {
        "ok": True,
        "payment": row,
        "vpa": UPI_VPA,
        "payee": UPI_NAME,
        "qr_data": upi_url if method == "upi" else "",
        "method": method,
    }


def _apply_paid(pay: dict) -> None:
    interval = pay.get("interval") or "month"
    pay["status"] = "PAID"
    pay["paid_until"] = _period_end(interval)
    pay["paid_at"] = datetime.now(timezone.utc).isoformat()
    email = (pay.get("email") or "").strip().lower()
    if not email or "@" not in email:
        return
    shop_id = hashlib.sha256(email.encode()).hexdigest()[:16]
    shops = _load_shops()
    shop = shops.get(shop_id) or {"usage": {}, "seats": [], "support": []}
    if shop.get("plan") == "Admin":
        return
    shop["email"] = pay.get("email")
    shop["phone"] = pay.get("phone") or ""
    shop["plan"] = pay.get("tier") or "Starter"
    shop["interval"] = interval
    shop["paid_until"] = pay["paid_until"]
    shop["last_txn_id"] = pay.get("txn_id")
    seats = [s for s in shop.get("seats") or [] if s != shop["email"]]
    shop["seats"] = [shop["email"], *seats][: SEAT_LIMIT.get(shop["plan"], 1)]
    shops[shop_id] = shop
    _save_shops(shops)


def _losung_status(txn_id: str) -> str:
    base = (os.environ.get("SAAS_ADMIN_URL") or "").strip().rstrip("/")
    if not base or not txn_id:
        return ""
    url = base + "/api/payment-status?txn_id=" + urllib.parse.quote(txn_id)
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            data = json.loads(resp.read().decode() or "{}")
    except Exception:
        return ""
    if not data.get("ok"):
        return ""
    return str(data.get("status") or "").upper()


@app.get("/api/payments/status")
def payment_status(txn_id: str = ""):
    if not txn_id:
        return {"ok": False, "message": "txn_id required"}
    payments = _load_payments()
    pay = next((p for p in payments if str(p.get("txn_id")) == txn_id), None)
    if not pay:
        return {"ok": False, "message": "Not found"}
    if str(pay.get("status") or "").upper() != "PAID" and _losung_status(txn_id) == "PAID":
        _apply_paid(pay)
        _save_payments(payments)
    return {"ok": True, "payment": pay}


@app.get("/api/payments")
def list_payments(product: str = "", status: str = "", q: str = "", key: str = ""):
    expected = _admin_password()
    if not key or not _password_matches(key, expected):
        return {"ok": False, "message": "Unauthorized"}
    rows = _load_payments()
    if product:
        rows = [r for r in rows if str(r.get("product", "")).lower() == product.lower()]
    if status:
        rows = [r for r in rows if str(r.get("status", "")).upper() == status.upper()]
    if q:
        qq = q.lower()
        rows = [
            r for r in rows
            if qq in " ".join(str(r.get(k) or "").lower() for k in ("email", "phone", "name", "txn_id", "tier", "upi_note", "method"))
        ]
    return {"ok": True, "payments": rows[:200]}


@app.patch("/api/payments")
async def update_payment(request: Request):
    """Mark payment status. Auth: PAYMENT_WEBHOOK_SECRET (from saas-admin) or legacy ADMIN_PASSWORD."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    secret = str(body.get("secret") or body.get("webhook_secret") or "")
    key = str(body.get("key") or "")
    expected_secret = _webhook_secret()
    authorized = False
    if expected_secret and secret and hmac.compare_digest(secret, expected_secret):
        authorized = True
    elif not expected_secret:
        authorized = True
    elif key and _password_matches(key, _admin_password()):
        authorized = True
    if not authorized:
        return {"ok": False, "message": "Unauthorized"}
    txn_id = str(body.get("txn_id") or body.get("txnId") or "")
    status = str(body.get("status") or "").upper()
    if not txn_id:
        return {"ok": False, "message": "txn_id required"}
    if status not in {"PAID", "PENDING", "CANCELLED"}:
        return {"ok": False, "message": "status must be PAID, PENDING, or CANCELLED"}
    payments = _load_payments()
    pay = next((p for p in payments if str(p.get("txn_id")) == txn_id), None)
    if not pay:
        return {"ok": False, "message": "Not found"}
    pay["status"] = status
    if status == "PAID":
        _apply_paid(pay)
    _save_payments(payments)
    _push_payment_to_saas_admin(pay)
    return {"ok": True, "payment": pay}


@app.post("/api/seats")
async def add_seat(shop_id: str = Form(...), email: str = Form(...), remove: str = Form("")):
    shops = _load_shops()
    shop = shops.get(shop_id)
    if not shop:
        return {"ok": False, "message": "Choose a plan first."}
    if shop.get("plan") not in {"Advanced", "Admin"}:
        return {"ok": False, "message": "Three seats are on Advanced."}
    email = email.strip()[:80]
    seats = list(shop.get("seats") or [])
    owner = shop.get("email") or ""
    if remove == "1":
        if email == owner:
            return {"ok": False, "message": "The owner seat stays."}
        shop["seats"] = [seat for seat in seats if seat != email]
    else:
        if email in seats:
            return {"ok": True, "shop": _shop_view(shop_id, shop)}
        if len(seats) >= 3:
            return {"ok": False, "message": "Advanced includes 3 seats."}
        seats.append(email)
        shop["seats"] = seats
    shops[shop_id] = shop
    _save_shops(shops)
    return {"ok": True, "shop": _shop_view(shop_id, shop)}


@app.post("/api/support")
async def support(shop_id: str = Form(...), message: str = Form(...)):
    shops = _load_shops()
    shop = shops.get(shop_id)
    if not shop or shop.get("plan") not in FULL:
        return {"ok": False, "message": "Priority support is on Pro and Advanced."}
    note = message.strip()[:500]
    if not note:
        return {"ok": False, "message": "Write a short note."}
    shop.setdefault("support", []).insert(0, {"message": note, "at": datetime.now(timezone.utc).isoformat()})
    shop["support"] = shop["support"][:20]
    shops[shop_id] = shop
    _save_shops(shops)
    return {"ok": True, "message": "Priority support has the note."}


@app.post("/api/onboarding")
async def onboarding(shop_id: str = Form(...), phone: str = Form(...)):
    shops = _load_shops()
    shop = shops.get(shop_id)
    if not shop or shop.get("plan") not in {"Advanced", "Admin"}:
        return {"ok": False, "message": "Onboarding calls are on Advanced."}
    phone = phone.strip()[:20]
    if len(phone) < 8:
        return {"ok": False, "message": "Enter a phone number for the call."}
    shop["onboarding"] = {"phone": phone, "at": datetime.now(timezone.utc).isoformat()}
    shops[shop_id] = shop
    _save_shops(shops)
    return {"ok": True, "message": "Onboarding call requested for " + phone + "."}


@app.get("/admin")
def admin_page(request: Request):
    if not _admin_ok(request):
        return _static_page("admin-login.html")
    return _static_page("index.html")


@app.post("/admin/login")
async def admin_login(request: Request, password: str = Form(...)):
    if not _password_matches(password.strip(), _admin_password()):
        page = (APP_DIR / "static" / "admin-login.html").read_text()
        page = page.replace("<!--error-->", "Wrong password.")
        return HTMLResponse(page, status_code=401)
    response = RedirectResponse("/admin", status_code=303)
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(
        "measulor_admin",
        _admin_cookie_value(),
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=60 * 60 * 12,
    )
    return response


@app.post("/api/admin")
async def become_admin(email: str = Form(...), code: str = Form(...), customer_id: str = Form("")):
    expected = os.environ.get("ADMIN_CODE", "measulor-demo")
    if code.strip() != expected:
        return {"ok": False, "message": "That admin code is wrong."}
    email = email.strip()[:80]
    if "@" not in email:
        return {"ok": False, "message": "Enter your email."}
    shop_id = hashlib.sha256(email.lower().encode()).hexdigest()[:16]
    shops = _load_shops()
    shop = shops.get(shop_id) or {"usage": {}, "seats": [], "support": []}
    shop["email"] = email
    shop["plan"] = "Admin"
    shop["interval"] = "year"
    others = [seat for seat in shop.get("seats") or [] if seat != email]
    shop["seats"] = [email, *others][:3]
    shops[shop_id] = shop
    _save_shops(shops)
    if customer_id:
        rows = _load()
        for row in rows:
            if row.get("id") == customer_id:
                row["shop_id"] = shop_id
        _save(rows)
    return {"ok": True, "shop": _shop_view(shop_id, shop)}


@app.get("/{full_path:path}")
def page_fallback(full_path: str):
    if full_path.startswith("static/"):
        static_dir = (APP_DIR / "static").resolve()
        target = (APP_DIR / full_path).resolve()
        if target.is_relative_to(static_dir) and target.is_file():
            return FileResponse(target)
    return _page()
