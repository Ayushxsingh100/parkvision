"""
ParkVision web application (Flask + Socket.IO).

Pages:  /            live overview (lot map, cameras, traffic, forecast)
        /book        reserve a bay (fuzzy recommendation, ANFIS price, PSO route)
        /gate        gate desk: issue a walk-in ticket
        /admin       operator console (sign-in required)
        /how-it-works  every algorithm explained with live outputs
        /verify/<id> ticket verification (target of the QR code)
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import time
import uuid
from datetime import timedelta

from flask import Flask, Response, abort, jsonify, render_template, request, send_file

from backend import lot, storage, timeutil
from backend.auth import admin_required, auth_bp, ensure_admin_account, rate_limited
from backend.config import Config
from backend.extensions import socketio
from backend.receipt_pdf import generate_receipt_pdf
from detection.plate_detector import normalise_plate
from soft_computing.anfis_pricing import ANFISDynamicPricingEngine
from soft_computing.fuzzy_allocation import FuzzySlotAllocator
from soft_computing.ga_optimizer import GeneticParkingOptimizer
from soft_computing.occupancy_forecaster import OccupancyForecastingEngine
from soft_computing.violation_evaluator import FuzzyViolationEvaluator

VEHICLE_TYPES = {"car": "Car / SUV", "bike": "Two-wheeler", "truck": "Van / truck"}
MAX_HOURS = 12

app = Flask(__name__, template_folder="../templates", static_folder="../static")
app.config["SECRET_KEY"] = Config.SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
app.register_blueprint(auth_bp, url_prefix="/api/auth")
socketio.init_app(app)

# ------------------------------------------------------------ AI engines

RUNTIME_TUNED_PATH = os.path.join(Config.DATA_DIR, "config_optimized.json")


def _load_tuned() -> dict:
    """Admin re-tunes (saved in DATA_DIR) win over the committed offline-tuned file."""
    for path in (RUNTIME_TUNED_PATH, Config.OPTIMIZED_CONFIG_PATH):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
    return {}


_tuned = _load_tuned()
allocator = FuzzySlotAllocator(custom_params=_tuned)
ga = GeneticParkingOptimizer(w1=_tuned.get("ga_weights", {}).get("w1_suitability", 2.0),
                             w2=_tuned.get("ga_weights", {}).get("w2_distance", 0.7))
pricing = ANFISDynamicPricingEngine()
forecaster = OccupancyForecastingEngine()
violations_fis = FuzzyViolationEvaluator(speed_limit_kmph=Config.SPEED_LIMIT_KMPH)


# ------------------------------------------------------------- helpers

def runtime():
    from backend.runtime import start_runtime
    return start_runtime()


def err(message: str, status: int = 400):
    return jsonify({"error": message}), status


def mask_plate(plate):
    """Public views never show full plates: PB32AB1234 -> PB32 •••• 34."""
    if not plate:
        return None
    return f"{plate[:4]} •••• {plate[-2:]}" if len(plate) > 6 else "••••"


def public_slot(s: dict) -> dict:
    return {k: s.get(k) for k in ("id", "camera_id", "slot_index", "x", "y", "effective_status")} | {
        "bay": int(s["slot_index"]) + 1,
        "reserved_until": s.get("reservation_end") if s.get("effective_status") == "reserved" else None,
    }


def quote(vehicle_type: str, hours: int, weather: str | None = None) -> dict:
    summary = storage.occupancy_summary()
    q = pricing.compute_tariff(vehicle_type=vehicle_type, occupancy_pct=summary["occupancy_pct"],
                               demand_velocity=_booking_momentum(), hour=timeutil.now().hour,
                               duration_hours=hours, weather_condition=weather)
    q["occupancy_pct"] = summary["occupancy_pct"]
    return q


def _booking_momentum() -> float:
    """Bookings in the last 30 minutes (the ANFIS 'demand' input)."""
    cutoff = timeutil.now() - timedelta(minutes=30)
    return float(sum(1 for b in storage.list_bookings(200)
                     if (timeutil.parse(b.get("created_at")) or cutoff) > cutoff))


def _int_arg(value, default, lo, hi):
    try:
        v = int(value)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def _validate_customer(data: dict):
    plate = normalise_plate(str(data.get("plate", "")))
    if not plate:
        return None, "Enter an Indian registration number, for example PB32AB1234."
    vtype = str(data.get("vehicle_type", "car"))
    if vtype not in VEHICLE_TYPES:
        return None, "Choose car, two-wheeler or van/truck."
    hours = _int_arg(data.get("hours", 1), 1, 1, MAX_HOURS)
    if hours is None:
        return None, f"Choose between 1 and {MAX_HOURS} hours."
    name = re.sub(r"\s+", " ", str(data.get("customer_name", "")).strip())[:60]
    phone = re.sub(r"\D", "", str(data.get("phone", "")))[-10:]
    if data.get("phone") and len(phone) != 10:
        return None, "Enter a 10-digit mobile number, or leave it empty."
    return {"plate": plate, "vehicle_type": vtype, "hours": hours, "customer_name": name, "phone": phone}, None


def _make_receipt(*, plate, vehicle_type, hours, q, start, booking=None) -> dict:
    rec = {
        "receipt_id": f"PV-{uuid.uuid4().hex[:8].upper()}",
        "plate": plate,
        "vehicle_type": vehicle_type,
        "hours": hours,
        "rate": q["effective_hourly_rate"],
        "base_rate": q["base_hourly_rate"],
        "pricing_multiplier": q["pricing_multiplier"],
        "tariff_label": q["tariff_label"],
        "total": q["total_amount"],
        "entry_time": start.isoformat(timespec="minutes"),
        "exit_time": (start + timedelta(hours=hours)).isoformat(timespec="minutes"),
        "created_at": timeutil.now_iso(),
        "source": "booking" if booking else "gate",
    }
    if booking:
        rec.update({"booking_ref": booking["booking_ref"], "bay": booking["bay"],
                    "customer_name": booking.get("customer_name", "")})
    storage.add_receipt(rec)
    return rec


def _public_receipt(rec: dict) -> dict:
    out = {k: rec.get(k) for k in ("receipt_id", "plate", "vehicle_type", "hours", "rate",
                                   "pricing_multiplier", "tariff_label", "total", "entry_time",
                                   "exit_time", "booking_ref", "bay", "source")}
    out["vehicle_label"] = VEHICLE_TYPES.get(rec.get("vehicle_type"), rec.get("vehicle_type"))
    out["pdf_url"] = f"/api/receipts/{rec['receipt_id']}.pdf"
    out["verify_url"] = f"/verify/{rec['receipt_id']}"
    return out


# --------------------------------------------------------------- pages

@app.context_processor
def inject_globals():
    return {"mode": Config.MODE, "speed_limit": Config.SPEED_LIMIT_KMPH}


_CHIP_FACTS = None


def chip_facts() -> dict:
    """Headline numbers of the signed-off chip, read from silicon/results (cached)."""
    global _CHIP_FACTS
    if _CHIP_FACTS is None:
        from backend.config import ROOT_DIR
        res = os.path.join(ROOT_DIR, "silicon", "results")
        facts = {"logic_cells": 8552, "scan_flops": 1255, "clock_mhz": 40, "die_um": 530.98,
                 "corners": 4, "drc": 0, "lvs": True, "test_coverage": 100.0}
        try:
            with open(os.path.join(res, "layout.json"), encoding="utf-8") as f:
                lay = json.load(f)
            facts.update(logic_cells=lay["standard_cells_logic"], scan_flops=lay["scan_flip_flops"],
                         clock_mhz=int(lay["clock_mhz"]), die_um=lay["die_um"][0])
            with open(os.path.join(res, "signoff.json"), encoding="utf-8") as f:
                so = json.load(f)
            timing = so.get("timing", {})
            facts["corners"] = sum(1 for c in timing.values() if isinstance(c, dict) and c.get("setup_worst_slack_ns", -1) >= 0
                                   and c.get("hold_worst_slack_ns", -1) >= 0)
            facts["drc"] = so.get("drc_magic", {}).get("violations", 0)
            facts["lvs"] = "match" in so.get("lvs", {}).get("result", "")
            with open(os.path.join(res, "dft.json"), encoding="utf-8") as f:
                facts["test_coverage"] = json.load(f)["test_coverage_pct"]
        except (OSError, KeyError, ValueError):
            pass
        _CHIP_FACTS = facts
    return _CHIP_FACTS


@app.route("/")
def page_overview():
    return render_template("overview.html", active="overview", chip=chip_facts())


@app.route("/book")
def page_book():
    return render_template("book.html", active="book")


@app.route("/gate")
def page_gate():
    return render_template("gate.html", active="gate")


@app.route("/admin")
def page_admin():
    return render_template("admin.html", active="admin")


@app.route("/chip")
def page_chip():
    return render_template("chip.html", active="chip")


@app.route("/how-it-works")
def page_how():
    return render_template("how.html", active="how")


@app.route("/verify/<receipt_id>")
def page_verify(receipt_id):
    rec = storage.get_receipt(receipt_id)
    status = "unknown"
    if rec:
        end = timeutil.parse(rec.get("exit_time"))
        status = "valid" if end and end > timeutil.now() else "expired"
        if rec.get("booking_ref"):
            b = storage.get_booking(rec["booking_ref"])
            if b and b.get("status") == "cancelled":
                status = "cancelled"
    return render_template("verify.html", active=None, receipt=_public_receipt(rec) if rec else None,
                           status=status, receipt_id=receipt_id)


# ---------------------------------------------------------- public API

@app.route("/api/status")
def api_status():
    rt = runtime()
    q = quote("car", 1)
    return jsonify({
        "mode": Config.MODE,
        "now": timeutil.now_iso(),
        "occupancy": storage.occupancy_summary(),
        "price_now": {"car_per_hour": q["effective_hourly_rate"], "multiplier": q["pricing_multiplier"],
                      "label": q["tariff_label"], "weather": q["weather_condition"]},
        "speed_limit_kmph": Config.SPEED_LIMIT_KMPH,
        "cameras": rt.camera_list(),
    })


@app.route("/api/cameras")
def api_cameras():
    return jsonify(runtime().camera_list())


@app.route("/api/cameras/<cam_id>/stream")
def api_camera_stream(cam_id):
    rt = runtime()
    if Config.MODE != "live":
        return err("Streams are only available in live mode. Demo mode plays /static/demo videos.", 404)

    def frames():
        while True:
            jpg = rt.latest_jpeg(cam_id)
            if jpg:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
            time.sleep(0.07)
    return Response(frames(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/api/slots")
def api_slots():
    runtime()
    slots = storage.list_slots()
    return jsonify({"summary": storage.occupancy_summary(), "slots": [public_slot(s) for s in slots]})


@app.route("/api/slots/recommend")
def api_recommend():
    runtime()
    vtype = request.args.get("vehicle_type", "car")
    if vtype not in VEHICLE_TYPES:
        return err("vehicle_type must be car, bike or truck.")
    ranked = lot.rank_bays(allocator, storage.list_slots(), vtype)
    return jsonify({"vehicle_type": vtype, "count": len(ranked), "best": ranked[0] if ranked else None,
                    "ranked": ranked[:15]})


@app.route("/api/pricing/quote")
def api_quote():
    runtime()
    vtype = request.args.get("vehicle_type", "car")
    hours = _int_arg(request.args.get("hours", 1), 1, 1, MAX_HOURS)
    if vtype not in VEHICLE_TYPES or hours is None:
        return err(f"Use vehicle_type car/bike/truck and hours 1-{MAX_HOURS}.")
    weather = request.args.get("weather")
    if weather and weather not in pricing.WEATHER_FACTORS:
        return err("weather must be clear, overcast, rain or storm.")
    return jsonify(quote(vtype, hours, weather))


@app.route("/api/forecast")
def api_forecast():
    runtime()
    occ = storage.occupancy_summary()["occupancy_pct"]
    return jsonify(forecaster.forecast_24h(occ, timeutil.now()))


@app.route("/api/route")
def api_route():
    runtime()
    slots = storage.list_slots()
    bay = _int_arg(request.args.get("bay"), None, 1, len(slots))
    if bay is None:
        return err(f"bay must be between 1 and {len(slots)}.")
    occupied = [int(s["slot_index"]) for s in slots if s["effective_status"] != "available"]
    return jsonify(lot.router().compute_route(bay - 1, occupied))


@app.route("/api/traffic")
def api_traffic():
    from backend import runtime as rt_mod
    runtime()
    with rt_mod._state_lock:
        events = [dict(e) for e in rt_mod.recent_events[:20]]
        cams = {k: dict(v) for k, v in rt_mod.camera_state.items()}
    for e in events:
        e["plate"] = mask_plate(e.get("plate"))
    return jsonify({"speed_limit_kmph": Config.SPEED_LIMIT_KMPH, "events": events, "cameras": cams})


@app.route("/api/allocate/batch", methods=["POST"])
@rate_limited("batch", limit=30, per_seconds=300)
def api_batch():
    runtime()
    data = request.get_json(silent=True) or {}
    vehicles = data.get("vehicles") or []
    if not isinstance(vehicles, list) or not 1 <= len(vehicles) <= 10:
        return err("Send 1 to 10 vehicles, each with an id and a type.")
    clean = []
    for i, v in enumerate(vehicles):
        vtype = (v or {}).get("type", "car")
        if vtype not in VEHICLE_TYPES:
            return err("Each vehicle type must be car, bike or truck.")
        clean.append({"id": str((v or {}).get("id") or f"V{i + 1}")[:12], "type": vtype})
    return jsonify(lot.batch_allocate(allocator, ga, storage.list_slots(), clean))


@app.route("/api/ai/metrics")
def api_ai_metrics():
    """Offline evaluation results, shown on the How it works page."""
    out = {"forecaster": forecaster.metrics, "fuzzy_tuning": {}, "allocator": allocator.describe()}
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "soft_computing", "fuzzy_tuning_metrics.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            out["fuzzy_tuning"] = json.load(f)
    chip = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "silicon", "results", "summary.json")
    if os.path.exists(chip):
        with open(chip, encoding="utf-8") as f:
            out["silicon"] = json.load(f)
        for key, name in (("signoff", "signoff.json"), ("dft", "dft.json")):
            extra = os.path.join(os.path.dirname(chip), name)
            if os.path.exists(extra):
                with open(extra, encoding="utf-8") as f:
                    out["silicon"][key] = json.load(f)
        lot = next((c for c in runtime().camera_list() if c.get("bay_engine")), None)
        if lot:
            out["silicon"]["bay_engine_in_use"] = lot["bay_engine"]
    return jsonify(out)


@app.route("/api/violations/evaluate")
def api_evaluate_speed():
    try:
        speed = float(request.args.get("speed", ""))
        conf = float(request.args.get("confidence", 0.9))
    except ValueError:
        return err("speed and confidence must be numbers.")
    if not (0 <= speed <= 200 and 0 <= conf <= 1):
        return err("speed must be 0-200 km/h and confidence 0-1.")
    return jsonify(violations_fis.evaluate_violation(speed, conf, 1.0))


# ------------------------------------------------------------ bookings

@app.route("/api/bookings", methods=["POST"])
@rate_limited("booking", limit=8, per_seconds=3600)
def api_create_booking():
    runtime()
    data = request.get_json(silent=True) or {}
    cust, problem = _validate_customer(data)
    if problem:
        return err(problem)
    slot_id = _int_arg(data.get("slot_id"), None, 1, 10_000)
    slot = next((s for s in storage.list_slots() if s["id"] == slot_id), None)
    if not slot:
        return err("Pick a bay on the map first.")
    if slot["effective_status"] != "available":
        return err(f"Bay {slot['slot_index'] + 1} was just taken. Pick another bay.", 409)

    q = quote(cust["vehicle_type"], cust["hours"])
    start = timeutil.now().replace(second=0, microsecond=0)
    booking = storage.add_booking({
        "booking_ref": f"BK-{uuid.uuid4().hex[:8].upper()}",
        "order_id": f"order_{uuid.uuid4().hex[:12]}",
        "slot_id": slot["id"], "slot_index": slot["slot_index"], "bay": slot["slot_index"] + 1,
        "camera_id": slot["camera_id"], **cust,
        "amount": q["total_amount"], "rate": q["effective_hourly_rate"],
        "pricing_multiplier": q["pricing_multiplier"], "tariff_label": q["tariff_label"],
        "start_time": start.isoformat(timespec="minutes"),
        "end_time": (start + timedelta(hours=cust["hours"])).isoformat(timespec="minutes"),
        "status": "awaiting_payment", "created_at": timeutil.now_iso(),
    })
    return jsonify({"booking_ref": booking["booking_ref"], "order_id": booking["order_id"],
                    "amount": booking["amount"], "bay": booking["bay"], "quote": q,
                    "start_time": booking["start_time"], "end_time": booking["end_time"]}), 201


@app.route("/api/bookings/<ref>/pay", methods=["POST"])
def api_pay_booking(ref):
    """Simulated payment confirmation. A real gateway would call this after verifying a signature."""
    data = request.get_json(silent=True) or {}
    booking = storage.get_booking(ref)
    if not booking or booking.get("order_id") != data.get("order_id"):
        return err("Booking not found.", 404)
    if booking["status"] == "confirmed":
        rec = storage.get_receipt_by_booking_ref(ref)
        return jsonify({"booking": _public_booking(booking), "receipt": _public_receipt(rec) if rec else None})
    if booking["status"] != "awaiting_payment":
        return err("This booking can no longer be paid.", 409)

    ok = storage.reserve_slot(booking["slot_id"], ref, booking["plate"], booking.get("customer_name", ""),
                              booking["start_time"], booking["end_time"])
    if not ok:
        storage.update_booking(ref, status="failed", failure="bay taken before payment completed")
        return err(f"Bay {booking['bay']} was taken while you were paying. You have not been charged.", 409)
    booking = storage.update_booking(ref, status="confirmed", paid_at=timeutil.now_iso(),
                                     payment_id=f"pay_demo_{uuid.uuid4().hex[:10]}")
    q = {"effective_hourly_rate": booking["rate"], "base_hourly_rate": booking["rate"],
         "pricing_multiplier": booking["pricing_multiplier"], "tariff_label": booking["tariff_label"],
         "total_amount": booking["amount"]}
    rec = _make_receipt(plate=booking["plate"], vehicle_type=booking["vehicle_type"], hours=booking["hours"],
                        q=q, start=timeutil.parse(booking["start_time"]), booking=booking)
    storage.add_log(camera_id="booking", level="info", message=f"Bay {booking['bay']} reserved ({ref})")
    socketio.emit("booking", {"bay": booking["bay"], "status": "reserved"})
    socketio.emit("slots", {"camera": booking["camera_id"], "summary": storage.occupancy_summary()})
    return jsonify({"booking": _public_booking(booking), "receipt": _public_receipt(rec)})


@app.route("/api/bookings/<ref>")
def api_get_booking(ref):
    booking = storage.get_booking(ref)
    if not booking:
        return err("Booking not found.", 404)
    return jsonify(_public_booking(booking))


@app.route("/api/bookings/<ref>/cancel", methods=["POST"])
def api_cancel_own_booking(ref):
    data = request.get_json(silent=True) or {}
    booking = storage.get_booking(ref)
    if not booking or booking.get("order_id") != data.get("order_id"):
        return err("Booking not found.", 404)
    storage.cancel_booking(ref)
    socketio.emit("slots", {"camera": booking["camera_id"], "summary": storage.occupancy_summary()})
    return jsonify({"status": "cancelled"})


def _public_booking(b: dict) -> dict:
    return {k: b.get(k) for k in ("booking_ref", "bay", "plate", "vehicle_type", "hours", "amount", "rate",
                                  "pricing_multiplier", "tariff_label", "start_time", "end_time", "status")}


# ---------------------------------------------------------------- gate

@app.route("/api/gate/tickets", methods=["POST"])
@rate_limited("gate", limit=20, per_seconds=3600)
def api_gate_ticket():
    runtime()
    cust, problem = _validate_customer(request.get_json(silent=True) or {})
    if problem:
        return err(problem)
    q = quote(cust["vehicle_type"], cust["hours"])
    rec = _make_receipt(plate=cust["plate"], vehicle_type=cust["vehicle_type"], hours=cust["hours"], q=q,
                        start=timeutil.now().replace(second=0, microsecond=0))
    storage.add_log(camera_id="gate", level="info", message=f"Walk-in ticket {rec['receipt_id']} issued")
    return jsonify(_public_receipt(rec)), 201


@app.route("/api/receipts/<receipt_id>.pdf")
def api_receipt_pdf(receipt_id):
    if not re.fullmatch(r"PV-[0-9A-F]{8}", receipt_id):
        abort(404)
    rec = storage.get_receipt(receipt_id)
    if not rec:
        abort(404)
    path = generate_receipt_pdf(
        receipt_id=rec["receipt_id"], plate=rec["plate"],
        vehicle_type_label=VEHICLE_TYPES.get(rec["vehicle_type"], rec["vehicle_type"]),
        hours=int(rec["hours"]), rate=float(rec["rate"]), total=float(rec["total"]),
        entry_time=timeutil.parse(rec["entry_time"]), exit_time=timeutil.parse(rec["exit_time"]),
        output_dir=Config.RECEIPTS_DIR, verify_url=request.host_url.rstrip("/") + f"/verify/{receipt_id}",
        multiplier=float(rec.get("pricing_multiplier", 1.0)), tariff_label=rec.get("tariff_label", ""),
        booking_ref=rec.get("booking_ref", ""), bay=f"Bay {rec['bay']}" if rec.get("bay") else "",
        customer_name=rec.get("customer_name", ""))
    return send_file(path, mimetype="application/pdf", download_name=f"{receipt_id}.pdf")


# --------------------------------------------------------------- admin

@app.route("/api/admin/overview")
@admin_required
def api_admin_overview():
    runtime()
    bookings = storage.list_bookings(500)
    receipts = storage.list_receipts(500)
    revenue = sum(float(r.get("total", 0)) for r in receipts)
    return jsonify({
        "occupancy": storage.occupancy_summary(),
        "bookings_confirmed": sum(1 for b in bookings if b.get("status") == "confirmed"),
        "receipts": len(receipts), "revenue": round(revenue, 2),
        "violations": len(storage.list_violations(2000)),
        "weather": pricing.current_weather,
    })


@app.route("/api/admin/bookings")
@admin_required
def api_admin_bookings():
    return jsonify(storage.list_bookings(_int_arg(request.args.get("limit", 100), 100, 1, 5000) or 100))


@app.route("/api/admin/receipts")
@admin_required
def api_admin_receipts():
    return jsonify(storage.list_receipts(_int_arg(request.args.get("limit", 100), 100, 1, 5000) or 100))


@app.route("/api/admin/violations")
@admin_required
def api_admin_violations():
    return jsonify(storage.list_violations(_int_arg(request.args.get("limit", 200), 200, 1, 5000) or 200))


@app.route("/api/admin/logs")
@admin_required
def api_admin_logs():
    return jsonify(storage.list_logs(_int_arg(request.args.get("limit", 200), 200, 1, 5000) or 200))


@app.route("/api/admin/slots")
@admin_required
def api_admin_slots():
    return jsonify(storage.list_slots())


@app.route("/api/admin/bookings/<ref>/cancel", methods=["POST"])
@admin_required
def api_admin_cancel(ref):
    b = storage.cancel_booking(ref)
    if not b:
        return err("Booking not found.", 404)
    storage.add_log(camera_id="admin", level="info", message=f"{request.admin['username']} cancelled {ref}")
    socketio.emit("slots", {"camera": b["camera_id"], "summary": storage.occupancy_summary()})
    return jsonify({"status": "cancelled"})


@app.route("/api/admin/slots/<int:slot_id>/maintenance", methods=["POST"])
@admin_required
def api_admin_maintenance(slot_id):
    on = bool((request.get_json(silent=True) or {}).get("maintenance"))
    if not storage.set_maintenance(slot_id, on):
        return err("Bay not found.", 404)
    storage.add_log(camera_id="admin", level="info",
                    message=f"Bay id {slot_id} {'closed for maintenance' if on else 'reopened'}")
    socketio.emit("slots", {"summary": storage.occupancy_summary()})
    return jsonify({"slot_id": slot_id, "maintenance": on})


@app.route("/api/admin/weather", methods=["POST"])
@admin_required
def api_admin_weather():
    weather = str((request.get_json(silent=True) or {}).get("weather", "")).lower()
    if weather not in pricing.WEATHER_FACTORS:
        return err("Choose clear, overcast, rain or storm.")
    pricing.current_weather = weather
    return jsonify({"weather": weather, "quote": quote("car", 1)})


@app.route("/api/admin/retune", methods=["POST"])
@admin_required
def api_admin_retune():
    """Re-run the PSO meta-tuner for the fuzzy allocator and GA weights."""
    global allocator, ga
    from soft_computing.pso_tuner import PSOTuner
    tuner = PSOTuner(lot.make_scenarios(40, seed=int(time.time()) % 1000), num_particles=16, max_iterations=15)
    res = tuner.save_optimized_config(RUNTIME_TUNED_PATH,
                                      extra={"ga_weights": _tuned.get("ga_weights", {"w1_suitability": 2.0,
                                                                                    "w2_distance": 0.7})})
    params = res["optimized_parameters"]
    allocator = FuzzySlotAllocator(custom_params=params)
    ga = GeneticParkingOptimizer(w1=params.get("ga_weights", {}).get("w1_suitability", 2.0),
                                 w2=params.get("ga_weights", {}).get("w2_distance", 0.7))
    storage.add_log(camera_id="admin", level="info", message=f"PSO re-tune finished, loss {res['best_loss']}")
    return jsonify(res)


@app.route("/api/admin/reset", methods=["POST"])
@admin_required
def api_admin_reset():
    storage.reset_runtime_data()
    storage.add_log(camera_id="admin", level="info", message=f"{request.admin['username']} reset demo data")
    socketio.emit("slots", {"summary": storage.occupancy_summary()})
    return jsonify({"status": "reset"})


@app.route("/api/admin/export/<kind>.csv")
@admin_required
def api_admin_export(kind):
    sources = {
        "bookings": (storage.list_bookings(5000), ["booking_ref", "bay", "plate", "customer_name", "phone",
                                                  "vehicle_type", "hours", "amount", "status", "start_time",
                                                  "end_time", "created_at"]),
        "receipts": (storage.list_receipts(5000), ["receipt_id", "plate", "vehicle_type", "hours", "rate",
                                                  "total", "entry_time", "exit_time", "source", "booking_ref"]),
        "violations": (storage.list_violations(5000), ["id", "timestamp", "kind", "camera_id", "plate", "speed",
                                                      "severity", "fine_amount", "confidence", "message"]),
        "logs": (storage.list_logs(5000), ["timestamp", "camera_id", "level", "message"]),
    }
    if kind not in sources:
        abort(404)
    rows, fields = sources[kind]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return Response(buf.getvalue().encode("utf-8-sig"), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="parkvision-{kind}.csv"'})


@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return err("Not found.", 404)
    return render_template("404.html", active=None), 404


@app.errorhandler(500)
def server_error(e):
    if request.path.startswith("/api/"):
        return err("Something went wrong on the server. Try again.", 500)
    return render_template("404.html", active=None, server_error=True), 500


def create_app():
    storage.init_storage()
    ensure_admin_account()
    runtime()
    return app
