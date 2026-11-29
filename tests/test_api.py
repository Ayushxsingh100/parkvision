import re

import pytest

from backend import storage
from backend.app import create_app


@pytest.fixture(scope="module")
def client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


def free_slot(client, n=0):
    slots = client.get("/api/slots").get_json()["slots"]
    return [s for s in slots if s["effective_status"] == "available"][n]


def book(client, slot_id, plate="PB32AB1234"):
    r = client.post("/api/bookings", json={"slot_id": slot_id, "plate": plate, "hours": 2})
    assert r.status_code == 201, r.get_json()
    order = r.get_json()
    return order, client.post(f"/api/bookings/{order['booking_ref']}/pay", json={"order_id": order["order_id"]})


def test_pages_render(client):
    for path in ["/", "/book", "/gate", "/admin", "/how-it-works"]:
        assert client.get(path).status_code == 200, path
    assert client.get("/missing").status_code == 404


def test_status_and_slots(client):
    st = client.get("/api/status").get_json()
    assert st["mode"] == "demo" and st["occupancy"]["total"] == 69
    slots = client.get("/api/slots").get_json()["slots"]
    assert "customer_name" not in slots[0] and "reserved_by" not in slots[0]


def test_booking_flow_and_double_booking(client):
    slot = free_slot(client)
    order, paid = book(client, slot["id"])
    assert paid.status_code == 200
    body = paid.get_json()
    assert body["booking"]["status"] == "confirmed" and body["receipt"]["bay"] == slot["bay"]
    # the same bay can no longer be booked
    r = client.post("/api/bookings", json={"slot_id": slot["id"], "plate": "DL3CAB1234", "hours": 1})
    assert r.status_code == 409
    # the PDF ticket and the verification page work
    rid = body["receipt"]["receipt_id"]
    pdf = client.get(f"/api/receipts/{rid}.pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    assert b"Valid." in client.get(f"/verify/{rid}").data


def test_race_two_orders_one_bay(client):
    slot = free_slot(client)
    a = client.post("/api/bookings", json={"slot_id": slot["id"], "plate": "KA01AB1111", "hours": 1}).get_json()
    b = client.post("/api/bookings", json={"slot_id": slot["id"], "plate": "KA01AB2222", "hours": 1}).get_json()
    first = client.post(f"/api/bookings/{a['booking_ref']}/pay", json={"order_id": a["order_id"]})
    second = client.post(f"/api/bookings/{b['booking_ref']}/pay", json={"order_id": b["order_id"]})
    assert first.status_code == 200 and second.status_code == 409


def test_cancel_frees_the_bay(client):
    slot = free_slot(client)
    order, _ = book(client, slot["id"], "TN09BC4321")
    r = client.post(f"/api/bookings/{order['booking_ref']}/cancel", json={"order_id": order["order_id"]})
    assert r.status_code == 200
    s = next(s for s in client.get("/api/slots").get_json()["slots"] if s["id"] == slot["id"])
    assert s["effective_status"] in ("available", "occupied")


@pytest.mark.parametrize("payload,msg", [
    ({"plate": "CANERA01", "hours": 1}, "Indian registration"),
    ({"plate": "PB32AB1234", "hours": "abc"}, "between 1 and 12"),
    ({"plate": "PB32AB1234", "hours": 99}, "between 1 and 12"),
    ({"plate": "PB32AB1234", "vehicle_type": "rocket"}, "car, two-wheeler"),
])
def test_gate_validation(client, payload, msg):
    r = client.post("/api/gate/tickets", json=payload)
    assert r.status_code == 400 and msg in r.get_json()["error"]


def test_admin_requires_login(client):
    for path in ["/api/admin/bookings", "/api/admin/violations", "/api/admin/export/bookings.csv"]:
        assert client.get(path).status_code == 401
    bad = client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert bad.status_code == 401
    tok = client.post("/api/auth/login", json={"username": "admin", "password": "test-password"}).get_json()["token"]
    h = {"Authorization": "Bearer " + tok}
    assert client.get("/api/admin/bookings", headers=h).status_code == 200
    csv = client.get("/api/admin/export/bookings.csv", headers=h)
    assert csv.status_code == 200 and b"booking_ref" in csv.data


def test_ai_endpoints(client):
    q = client.get("/api/pricing/quote?vehicle_type=truck&hours=8").get_json()
    assert 0.7 <= q["pricing_multiplier"] <= 2.5 and q["stay_discount_factor"] == 0.8
    rec = client.get("/api/slots/recommend?vehicle_type=car").get_json()
    assert rec["count"] > 0 and rec["ranked"][0]["score"] >= rec["ranked"][-1]["score"]
    route = client.get("/api/route?bay=50").get_json()
    assert route["off_road_samples"] == 0
    batch = client.post("/api/allocate/batch", json={"vehicles": [{"id": "A", "type": "truck"}, {"id": "B", "type": "car"}]}).get_json()
    bays = [a["bay"] for a in batch["allocations"]]
    assert len(bays) == len(set(bays)) == 2
    assert batch["total_fitness"] >= batch["greedy_fitness"] - 1e-6
    assert len(client.get("/api/forecast").get_json()["hourly_projections"]) == 24


def test_public_views_mask_plates():
    from backend.app import mask_plate
    assert mask_plate("PB32AB1234") == "PB32 •••• 34"
    assert not re.search(r"AB12", mask_plate("PB32AB1234"))


def test_chip_page_and_browser_build(client):
    r = client.get("/chip")
    assert r.status_code == 200
    assert b"Run the chip" in r.data
    w = client.get("/static/chip/bay_engine.wasm")
    assert w.status_code == 200
    assert w.data[:4] == b"\x00asm"
    assert w.mimetype == "application/wasm"
    m = client.get("/static/chip/manifest.json").get_json()
    assert m["num_bays"] == 69 and len(m["positions"]) == 69
    assert m["bist_golden"] == "1077179D"
    for f in m["frames"]:
        assert client.get(f["photo"]).status_code == 200
        assert client.get(f["edges"]).status_code == 200
        assert len(f["software_counts"]) == 69


def test_metrics_include_signoff_and_dft(client):
    m = client.get("/api/ai/metrics").get_json()
    si = m.get("silicon", {})
    assert si.get("signoff", {}).get("lvs", {}).get("result", "").startswith("Circuits match uniquely")
    assert si.get("dft", {}).get("test_coverage_pct") == 100.0


def test_home_shows_real_footage_and_die(client):
    lot = next(c for c in client.get("/api/cameras").get_json() if c["type"] == "lot")
    assert lot["clean_video"].endswith("-clean.mp4")
    assert client.get(lot["clean_video"]).status_code == 200
    page = client.get("/").data.decode()
    assert "/static/img/die.jpg" in page and "8,552" in page and "DRC and LVS clean" in page
    flops = client.get("/static/chip/flops.json").get_json()
    assert len(flops) == 1255
    counters = [f for f in flops if f[2] == "cnt"]
    assert len(counters) == 69 * 13                          # 13-bit counter per bay, bay index = bit // 13
    assert all(0 <= f[0] <= 1 and 0 <= f[1] <= 1 for f in flops)
