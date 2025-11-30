from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Dict, Any, List
import random
import time
import hashlib

# Simple demo pricing
FUEL_PRICE_PER_LITRE = 110  # ₹ per litre
DELIVERY_BASE_FEE = 60      # ₹ flat delivery fee

app = FastAPI()

# CORS: allow local HTML frontends to call this backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:9000",
        "http://127.0.0.1:9000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "file://",
        "*",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory storage (demo only)
REQUESTS: Dict[int, Dict[str, Any]] = {}
HISTORY_BY_PHONE: Dict[str, List[Dict[str, Any]]] = {}
PARTNERS: Dict[int, Dict[str, Any]] = {
    1: {"id": 1, "name": "Vivek", "phone": "+91 96769 66821", "current_location": None, "status": "available", "rating": 4.8, "completed": 12, "vehicle": "Bullet 350 - TN01AB1234"},
    2: {"id": 2, "name": "Ramu", "phone": "+91 90000 00002", "current_location": None, "status": "available", "rating": 4.6, "completed": 8, "vehicle": "Activa 125 - KA05CD5678"},
    3: {"id": 3, "name": "Ravi", "phone": "+91 90000 00003", "current_location": None, "status": "available", "rating": 4.9, "completed": 25, "vehicle": "TVS Jupiter 125 - AP09EF9012"},
}

RATINGS: List[Dict[str, Any]] = []
SHARED_TOKENS: Dict[str, Dict[str, Any]] = {}  # token: {req_id, expires}

class FuelRequest(BaseModel):
    name: str
    phone: str
    qty: int
    payment: str
    lat: float
    lng: float
    emergency: bool = False
    vehicle_type: str = ""
    vehicle_number: str = ""

class LocPayload(BaseModel):
    lat: float
    lng: float

class OTPVerify(BaseModel):
    otp: int

class PaymentPayload(BaseModel):
    method: str = "upi"

class RatingPayload(BaseModel):
    req_id: int
    partner_id: int
    rating: float
    review: str = ""

class SOSPayload(BaseModel):
    phone: str
    lat: float
    lng: float
    msg: str = "SOS from user"


def _log_history(phone: str, record: Dict[str, Any]):
    HISTORY_BY_PHONE.setdefault(phone, []).append(record)

def _create_request(req: FuelRequest) -> Dict[str, Any]:
    '''Internal helper to create normal or emergency requests.'''
    req_id = int(time.time() * 1000)

    # Pick nearest available partner by simplistic logic: first available
    available = [p for p in PARTNERS.values() if p["status"] == "available"]
    if available:
        partner = available[0]
        PARTNERS[partner["id"]]["status"] = "busy"
    else:
        partner = random.choice(list(PARTNERS.values()))

    otp = random.randint(1000, 9999)
    eta_seconds = random.randint(60, 240)

    # Pricing logic
    fuel_cost = FUEL_PRICE_PER_LITRE * req.qty
    delivery_fee = DELIVERY_BASE_FEE
    total_amount = fuel_cost + delivery_fee

    pricing = {
        "price_per_litre": FUEL_PRICE_PER_LITRE,
        "qty": req.qty,
        "fuel_cost": fuel_cost,
        "delivery_fee": delivery_fee,
        "total_amount": total_amount,
        "currency": "INR",
    }

    REQUESTS[req_id] = {
        "id": req_id,
        "status": "assigned",
        "assigned_partner_id": partner["id"],
        "otp": otp,
        "eta_seconds": eta_seconds,
        "details": req.dict(),
        "emergency": req.emergency,
        "pricing": pricing,
        "payment_status": "pending",
        "created_at": time.time(),
        "events": [{"ts": time.time(), "ev": "created"}],
    }

    # Log history for phone
    _log_history(req.phone, {"req_id": req_id, "created_at": time.time(), "pricing": pricing, "status": "assigned"})

    return {
        "request_id": req_id,
        "assigned_partner": partner,
        "otp": otp,
        "eta_seconds": eta_seconds,
        "emergency": req.emergency,
        "pricing": pricing,
    }

@app.post("/request")
def create_request(req: FuelRequest):
    req.emergency = False
    return _create_request(req)

@app.post("/emergency")
def emergency_request(req: FuelRequest):
    req.emergency = True
    return _create_request(req)

@app.get("/status/{req_id}")
def get_status(req_id: int):
    r = REQUESTS.get(req_id)
    if not r:
        raise HTTPException(status_code=404, detail="request not found")

    partner = PARTNERS.get(r["assigned_partner_id"])

    return {
        "request_id": r["id"],
        "status": r["status"],
        "details": r["details"],
        "otp": r["otp"] if r["status"] != "delivered" else None,
        "assigned_partner": {
            "id": partner["id"],
            "name": partner["name"],
            "phone": partner["phone"],
            "current_location": partner["current_location"],
            "status": partner["status"],
            "rating": partner.get("rating"),
            "completed": partner.get("completed", 0),
            "vehicle": partner.get("vehicle", ""),
        },
        "eta_seconds": r.get("eta_seconds"),
        "emergency": r.get("emergency", False),
        "pricing": r.get("pricing"),
        "payment_status": r.get("payment_status", "pending"),
    }

@app.post("/partner/{partner_id}/location")
def update_partner_location(partner_id: int, loc: LocPayload):
    p = PARTNERS.get(partner_id)
    if not p:
        raise HTTPException(status_code=404, detail="partner not found")

    p["current_location"] = {"lat": loc.lat, "lng": loc.lng, "ts": time.time()}
    # Keep busy until delivery completes
    if p["status"] == "available":
        p["status"] = "busy"

    return {"status": "ok", "partner_id": partner_id, "location": p["current_location"]}

@app.post("/complete/{req_id}")
def complete(req_id: int, data: OTPVerify):
    r = REQUESTS.get(req_id)
    if not r:
        raise HTTPException(status_code=404, detail="request not found")

    if r["otp"] != data.otp:
        return {"status": "failed", "message": "OTP incorrect"}

    r["status"] = "delivered"
    r["events"].append({"ts": time.time(), "ev": "delivered"})

    pid = r["assigned_partner_id"]
    if pid in PARTNERS:
        PARTNERS[pid]["status"] = "available"
        PARTNERS[pid]["completed"] = PARTNERS[pid].get("completed", 0) + 1

    # Log history status
    phone = r["details"].get("phone")
    if phone:
        _log_history(phone, {"req_id": req_id, "delivered_at": time.time(), "status": "delivered"})

    return {"status": "success", "message": "Delivery complete"}

@app.post("/pay/{req_id}")
def mark_paid(req_id: int, payload: PaymentPayload):
    r = REQUESTS.get(req_id)
    if not r:
        raise HTTPException(status_code=404, detail="request not found")

    r["payment_status"] = "paid"
    r["events"].append({"ts": time.time(), "ev": f"paid_via_{payload.method}"})

    # Log history
    phone = r["details"].get("phone")
    if phone:
        _log_history(phone, {"req_id": req_id, "paid_at": time.time(), "amount": r["pricing"]["total_amount"]})

    return {"status": "success", "message": "Payment marked as paid"}

@app.get("/partners")
def list_partners():
    return list(PARTNERS.values())

@app.get("/partner/{partner_id}/profile")
def partner_profile(partner_id: int):
    p = PARTNERS.get(partner_id)
    if not p:
        raise HTTPException(status_code=404, detail="partner not found")
    return p

@app.post("/rate")
def rate_partner(payload: RatingPayload):
    if payload.req_id not in REQUESTS:
        raise HTTPException(status_code=404, detail="request not found")
    rating = {"req_id": payload.req_id, "partner_id": payload.partner_id, "rating": payload.rating, "review": payload.review, "ts": time.time()}
    RATINGS.append(rating)

    # update aggregate rating simple average
    p = PARTNERS.get(payload.partner_id)
    if p:
        prev = p.get("rating", 0)
        count = p.get("completed", 0)
        # naive update
        p["rating"] = round(((prev * count) + payload.rating) / max(1, count + 1), 2)

    return {"status": "success", "message": "Rating submitted"}

@app.get("/history/{phone}")
def get_history(phone: str):
    return HISTORY_BY_PHONE.get(phone, [])

@app.post("/sos")
def send_sos(payload: SOSPayload):
    # In a real system, triggers SMS/Push/Call to contacts + admin
    event = {"ts": time.time(), "ev": "sos", "phone": payload.phone, "lat": payload.lat, "lng": payload.lng, "msg": payload.msg}
    # store in recent requests as special record
    HISTORY_BY_PHONE.setdefault(payload.phone, []).append({"sos": True, "lat": payload.lat, "lng": payload.lng, "ts": time.time(), "msg": payload.msg})
    return {"status": "ok", "message": "SOS received. Nearby partners alerted (simulated).", "alerted_partners": [p["id"] for p in PARTNERS.values()][:2]}

@app.post("/share/{req_id}")
def create_share(req_id: int):
    if req_id not in REQUESTS:
        raise HTTPException(status_code=404, detail="request not found")
    token = hashlib.sha1(f"{req_id}:{time.time()}".encode()).hexdigest()[:12]
    SHARED_TOKENS[token] = {"req_id": req_id, "expires": time.time() + 60 * 60}
    # Return a local tracking URL so the front-end can open/copy it directly
    return {"share_token": token, "expires_in_sec": 3600, "url": f"http://127.0.0.1:8000/share/status/{token}"}

@app.get("/share/status/{token}")
def share_status(token: str):
    v = SHARED_TOKENS.get(token)
    if not v:
        raise HTTPException(status_code=404, detail="token not found")
    req = REQUESTS.get(v["req_id"])
    return {"request": req}
