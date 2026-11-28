"""File-based storage for slots, bookings, receipts, violations and logs.

Design notes
------------
* Everything is plain JSON / JSON-lines under ``Config.DATA_DIR`` so the project
  runs without a database server. Writes go to a temp file and are swapped in
  atomically, guarded by one process-wide lock (the app runs as one process).
* The *physical* state of a bay (is a car standing in it?) changes many times a
  second and comes from the camera pipeline, so it lives in memory only
  (``set_physical_statuses``). Reservations and maintenance flags are durable and
  live in ``slots.json``. ``list_slots`` merges both views.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from typing import Any, Dict, List, Optional

from backend import timeutil
from backend.config import Config

_lock = threading.RLock()
_physical: Dict[tuple, str] = {}          # (camera_id, slot_index) -> "filled" | "empty"
_appends: Dict[str, int] = {}

_JSON_FILES = {
    "admins.json": [],
    "slots.json": [],
    "bookings.json": [],
    "receipts.json": [],
}
_JSONL_FILES = ("vehicles.jsonl", "violations.jsonl", "logs.jsonl")

_RESERVATION_FIELDS = (
    "booking_ref", "reserved_by", "customer_name", "reservation_start", "reservation_end",
)


# ---------------------------------------------------------------- low level

def _path(name: str) -> str:
    return os.path.join(Config.DATA_DIR, name)


def init_storage() -> None:
    os.makedirs(Config.DATA_DIR, exist_ok=True)
    os.makedirs(Config.RECEIPTS_DIR, exist_ok=True)
    for name, default in _JSON_FILES.items():
        if not os.path.exists(_path(name)):
            _write_json(name, default)
    for name in _JSONL_FILES:
        if not os.path.exists(_path(name)):
            open(_path(name), "a", encoding="utf-8").close()


def _read_json(name: str) -> List[Dict[str, Any]]:
    try:
        with open(_path(name), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _write_json(name: str, items: List[Dict[str, Any]]) -> None:
    fp = _path(name)
    tmp = f"{fp}.{uuid.uuid4().hex}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, fp)


def _append_jsonl(name: str, obj: Dict[str, Any]) -> None:
    with open(_path(name), "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")


def _read_jsonl(name: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        with open(_path(name), "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except FileNotFoundError:
        pass
    return out


def _trim_jsonl(name: str, keep: int) -> None:
    items = _read_jsonl(name)
    if len(items) <= keep:
        return
    fp = _path(name)
    tmp = f"{fp}.{uuid.uuid4().hex}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for obj in items[-keep:]:
            f.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
    os.replace(tmp, fp)


def _append_and_trim(name: str, obj: Dict[str, Any], keep: int) -> None:
    """Append one JSON line; every 200 appends cut the file back to the newest ``keep`` lines."""
    _append_jsonl(name, obj)
    _appends[name] = _appends.get(name, 0) + 1
    if _appends[name] >= 200:
        _trim_jsonl(name, keep)
        _appends[name] = 0


def reset_runtime_data() -> None:
    """Delete bookings, receipts, violations, vehicles and logs (keeps admins and slot layout)."""
    with _lock:
        init_storage()
        for name in ("bookings.json", "receipts.json"):
            _write_json(name, [])
        for name in _JSONL_FILES:
            open(_path(name), "w", encoding="utf-8").close()
        slots = _read_json("slots.json")
        for s in slots:
            _clear_reservation(s)
            s["maintenance"] = False
        _write_json("slots.json", slots)


# ------------------------------------------------------------------- admins

def get_admin_by_username(username: str) -> Optional[Dict[str, Any]]:
    username = (username or "").strip()
    with _lock:
        init_storage()
        return next((a for a in _read_json("admins.json") if a.get("username") == username), None)


def create_admin(username: str, password_hash: str) -> Dict[str, Any]:
    username = (username or "").strip()
    if not username:
        raise ValueError("username required")
    with _lock:
        init_storage()
        admins = _read_json("admins.json")
        if any(a.get("username") == username for a in admins):
            raise ValueError("username exists")
        admin = {
            "id": max([int(a.get("id", 0)) for a in admins] or [0]) + 1,
            "username": username,
            "password_hash": password_hash,
        }
        admins.append(admin)
        _write_json("admins.json", admins)
        return admin


def count_admins() -> int:
    with _lock:
        init_storage()
        return len(_read_json("admins.json"))


# -------------------------------------------------------------------- slots

def _clear_reservation(s: Dict[str, Any]) -> None:
    s["reservation_status"] = "none"
    for key in _RESERVATION_FIELDS:
        s[key] = None


def ensure_parking_slots(camera_id: str, coordinates: List[Any]) -> None:
    """Create one slot record per bay rectangle (x, y) for a camera, keeping existing ones."""
    camera_id = str(camera_id)
    with _lock:
        init_storage()
        slots = _read_json("slots.json")
        by_key = {(s.get("camera_id"), int(s.get("slot_index", -1))): s for s in slots}
        changed = False
        for idx, coord in enumerate(coordinates):
            existing = by_key.get((camera_id, idx))
            if existing:
                if "x" not in existing and coord is not None:
                    existing["x"], existing["y"] = int(coord[0]), int(coord[1])
                    changed = True
                continue
            slot = {
                "id": max([int(s.get("id", 0)) for s in slots] or [0]) + 1,
                "camera_id": camera_id,
                "slot_index": idx,
                "maintenance": False,
                "reservation_status": "none",
            }
            if coord is not None:
                slot["x"], slot["y"] = int(coord[0]), int(coord[1])
            slots.append(slot)
            changed = True
        if changed:
            _write_json("slots.json", slots)


def set_physical_statuses(camera_id: str, statuses: List[str]) -> None:
    """Record what the camera currently sees in each bay (in memory, very cheap)."""
    camera_id = str(camera_id)
    with _lock:
        for idx, status in enumerate(statuses):
            _physical[(camera_id, idx)] = "filled" if status == "filled" else "empty"


def list_slots() -> List[Dict[str, Any]]:
    now = timeutil.now()
    with _lock:
        init_storage()
        slots = _read_json("slots.json")
        expired = False
        for s in slots:
            if s.get("reservation_status") == "reserved":
                end = timeutil.parse(s.get("reservation_end"))
                if end is None or end < now:
                    _clear_reservation(s)
                    expired = True
        if expired:
            _write_json("slots.json", slots)

        for s in slots:
            s["status"] = _physical.get((s.get("camera_id"), int(s.get("slot_index", -1))), "empty")
            if s.get("maintenance"):
                s["effective_status"] = "maintenance"
            elif s["status"] == "filled":
                s["effective_status"] = "occupied"
            elif s.get("reservation_status") == "reserved":
                s["effective_status"] = "reserved"
            else:
                s["effective_status"] = "available"
        return slots


def occupancy_summary() -> Dict[str, Any]:
    slots = list_slots()
    total = len(slots)
    counts = {"available": 0, "occupied": 0, "reserved": 0, "maintenance": 0}
    for s in slots:
        counts[s["effective_status"]] += 1
    filled = counts["occupied"]
    return {
        "total": total,
        **counts,
        "occupancy_pct": round(filled / total * 100.0, 1) if total else 0.0,
    }


def reserve_slot(slot_id: int, booking_ref: str, plate: str, customer_name: str,
                 start_time: str, end_time: str) -> bool:
    """Atomically reserve a bay. Returns False if it is taken, closed or unknown."""
    with _lock:
        slots = list_slots()
        target = next((s for s in slots if int(s.get("id", -1)) == int(slot_id)), None)
        if not target or target["effective_status"] != "available":
            return False
        target.update({
            "reservation_status": "reserved",
            "booking_ref": booking_ref,
            "reserved_by": plate,
            "customer_name": customer_name,
            "reservation_start": start_time,
            "reservation_end": end_time,
        })
        _write_json("slots.json", _strip_runtime(slots))
        return True


def set_maintenance(slot_id: int, maintenance: bool) -> bool:
    with _lock:
        slots = _read_json("slots.json")
        target = next((s for s in slots if int(s.get("id", -1)) == int(slot_id)), None)
        if not target:
            return False
        target["maintenance"] = bool(maintenance)
        _write_json("slots.json", slots)
        return True


def _strip_runtime(slots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove fields that are computed on read before saving."""
    return [{k: v for k, v in s.items() if k not in ("status", "effective_status")} for s in slots]


# ---------------------------------------------------------- events & logs

def add_vehicle(*, plate: Optional[str], speed: Optional[float], camera_id: str,
                violation: bool = False) -> None:
    with _lock:
        init_storage()
        _append_and_trim("vehicles.jsonl", keep=Config.MAX_LOG_LINES, obj={
            "plate": plate,
            "speed": round(speed, 1) if speed is not None else None,
            "violation": bool(violation),
            "camera_id": str(camera_id),
            "timestamp": timeutil.now_iso(),
        })


def add_violation(*, kind: str, camera_id: str, fine_amount: float, plate: Optional[str] = None,
                  speed: Optional[float] = None, severity: Optional[str] = None,
                  confidence: Optional[float] = None, slot_index: Optional[int] = None,
                  message: str = "") -> Dict[str, Any]:
    obj = {
        "id": f"VIO-{uuid.uuid4().hex[:8].upper()}",
        "kind": kind,                      # "speeding" | "overstay"
        "plate": plate,
        "speed": round(speed, 1) if speed is not None else None,
        "camera_id": str(camera_id),
        "slot_index": slot_index,
        "fine_amount": float(fine_amount),
        "severity": severity,
        "confidence": confidence,
        "message": message,
        "timestamp": timeutil.now_iso(),
    }
    with _lock:
        init_storage()
        _append_and_trim("violations.jsonl", obj, keep=Config.MAX_LOG_LINES)
    return obj


def list_vehicles(limit: int = 100) -> List[Dict[str, Any]]:
    with _lock:
        init_storage()
        return _read_jsonl("vehicles.jsonl")[-limit:][::-1]


def list_violations(limit: int = 200) -> List[Dict[str, Any]]:
    with _lock:
        init_storage()
        return _read_jsonl("violations.jsonl")[-limit:][::-1]


def add_log(*, camera_id: str, level: str, message: str) -> Dict[str, Any]:
    obj = {
        "camera_id": str(camera_id),
        "level": (level or "info").lower(),
        "message": str(message),
        "timestamp": timeutil.now_iso(),
    }
    with _lock:
        init_storage()
        _append_and_trim("logs.jsonl", obj, keep=Config.MAX_LOG_LINES)
    return obj


def list_logs(limit: int = 200) -> List[Dict[str, Any]]:
    with _lock:
        init_storage()
        return _read_jsonl("logs.jsonl")[-limit:][::-1]


# ---------------------------------------------------------------- receipts

def add_receipt(rec: Dict[str, Any]) -> None:
    with _lock:
        init_storage()
        receipts = _read_json("receipts.json")
        receipts.append(rec)
        _write_json("receipts.json", receipts)


def get_receipt(receipt_id: str) -> Optional[Dict[str, Any]]:
    receipt_id = (receipt_id or "").strip()
    with _lock:
        init_storage()
        return next((r for r in _read_json("receipts.json") if r.get("receipt_id") == receipt_id), None)


def get_receipt_by_booking_ref(booking_ref: str) -> Optional[Dict[str, Any]]:
    key = str(booking_ref).strip()
    with _lock:
        init_storage()
        return next((r for r in _read_json("receipts.json") if str(r.get("booking_ref")) == key), None)


def list_receipts(limit: int = 100) -> List[Dict[str, Any]]:
    with _lock:
        init_storage()
        return _read_json("receipts.json")[-limit:][::-1]


# ---------------------------------------------------------------- bookings

def add_booking(booking: Dict[str, Any]) -> Dict[str, Any]:
    with _lock:
        init_storage()
        bookings = _read_json("bookings.json")
        booking = dict(booking)
        booking["id"] = max([int(b.get("id", 0)) for b in bookings] or [0]) + 1
        bookings.append(booking)
        _write_json("bookings.json", bookings)
        return booking


def update_booking(booking_ref: str, **fields: Any) -> Optional[Dict[str, Any]]:
    with _lock:
        bookings = _read_json("bookings.json")
        target = next((b for b in bookings if b.get("booking_ref") == booking_ref), None)
        if not target:
            return None
        target.update(fields)
        _write_json("bookings.json", bookings)
        return target


def get_booking_by_order(order_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        init_storage()
        return next((b for b in _read_json("bookings.json") if b.get("order_id") == order_id), None)


def get_booking(booking_ref: str) -> Optional[Dict[str, Any]]:
    key = str(booking_ref).strip()
    with _lock:
        init_storage()
        return next((b for b in _read_json("bookings.json") if b.get("booking_ref") == key), None)


def list_bookings(limit: int = 100) -> List[Dict[str, Any]]:
    with _lock:
        init_storage()
        return _read_json("bookings.json")[-limit:][::-1]


def cancel_booking(booking_ref: str) -> Optional[Dict[str, Any]]:
    key = str(booking_ref).strip()
    with _lock:
        bookings = _read_json("bookings.json")
        target = next((b for b in bookings if b.get("booking_ref") == key), None)
        if not target or target.get("status") == "cancelled":
            return target
        target["status"] = "cancelled"
        _write_json("bookings.json", bookings)

        slots = _read_json("slots.json")
        for s in slots:
            if s.get("booking_ref") == key:
                _clear_reservation(s)
        _write_json("slots.json", slots)
        return target
