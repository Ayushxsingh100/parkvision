import numpy as np
import pytest

from detection.plate_detector import normalise_plate
from detection.speed_detector import SpeedDetector
from soft_computing.fuzzy_allocation import FuzzySlotAllocator
from soft_computing.occupancy_forecaster import OccupancyForecastingEngine
from soft_computing.pso_router import PSORouteOptimizer
from soft_computing.violation_evaluator import FuzzyViolationEvaluator


@pytest.mark.parametrize("raw,expected", [
    ("pb 32 ab 1234", "PB32AB1234"),
    ("DL3CAB1234", "DL3CAB1234"),
    ("MH12-DE-1433", "MH12DE1433"),
    ("PB32AB12O4", "PB32AB1204"),      # O read instead of 0
    ("22BH1234AA", "22BH1234AA"),      # Bharat series
    ("CANERA01", None),                # CCTV overlay text must be rejected
    ("ANNKE", None),
    ("", None),
])
def test_plate_normalisation(raw, expected):
    assert normalise_plate(raw) == expected


def test_two_line_speed_uses_video_time_and_interpolates():
    # Frame 400x400, lines at y=100 and y=300, 10 m apart. Car moves 20 px per 0.1 s
    # = 200 px/s; 200 px between lines -> 1.0 s -> 36 km/h.
    sd = SpeedDetector([0, .25, 1, .25], [0, .75, 1, .75], 10.0, (400, 400))
    speed = None
    for i in range(30):
        out = sd.update("car", (200, 10 + 20 * i), i * 0.1)
        speed = speed or out
    assert speed == pytest.approx(36.0, rel=0.02)


def test_fast_car_jumping_past_a_line_is_not_missed():
    sd = SpeedDetector([0, .25, 1, .25], [0, .75, 1, .75], 10.0, (400, 400))
    results = [sd.update("car", (200, y), t) for t, y in enumerate([20, 180, 340])]
    assert any(r is not None for r in results)


def test_displacement_fallback_for_overhead_camera():
    sd = SpeedDetector([0, .1, 1, .1], [0, .9, 1, .9], 5.0, (400, 400), px_per_meter=50)
    for i in range(10):                     # 100 px/s = 2 m/s = 7.2 km/h, never crosses line 2
        sd.update("car", (200, 100 + 10 * i), i * 0.1)
    out = sd.forget([])
    assert out and out[0][2] == "displacement"
    assert out[0][1] == pytest.approx(7.2, rel=0.05)


def test_fuzzy_prefers_closer_quieter_roomier_bays():
    fis = FuzzySlotAllocator()
    near, _ = fis.calculate_suitability(5, 0.2, 92, "car")
    far, _ = fis.calculate_suitability(45, 0.2, 92, "car")
    busy, _ = fis.calculate_suitability(5, 0.95, 92, "car")
    tight_truck, _ = fis.calculate_suitability(10, 0.3, 35, "truck")
    roomy_truck, _ = fis.calculate_suitability(10, 0.3, 92, "truck")
    assert near > far and near > busy and roomy_truck > tight_truck


def test_fuzzy_vectorised_matches_scalar():
    fis = FuzzySlotAllocator()
    d, c, a = np.array([5, 20, 40.0]), np.array([0.1, 0.5, 0.9]), np.array([92, 65, 35.0])
    many, _ = fis.score_many(d, c, a, 2.0)
    one = [fis.calculate_suitability(d[i], c[i], a[i], "car")[0] for i in range(3)]
    assert np.allclose(np.round(many, 1), one)


@pytest.mark.parametrize("bay", [1, 20, 30, 44, 60, 69])
def test_pso_route_stays_on_aisles(bay):
    r = PSORouteOptimizer().compute_route(bay - 1, occupied_slot_indices=list(range(0, 69, 2)))
    assert r["off_road_samples"] == 0
    assert r["distance_m"] > 0 and r["svg_path"].startswith("M ")


def test_route_direction_side():
    r = PSORouteOptimizer().compute_route(43, [])     # bay 44 opens west onto aisle 2
    assert r["directions"][-1] == "Bay 44 is on your right."  # driving south, west is on the right


def test_forecaster_numpy_inference():
    from datetime import datetime
    f = OccupancyForecastingEngine()
    assert f.model is not None, "run tools/train_forecaster.py to create the weights"
    out = f.forecast_24h(60.0, datetime(2026, 12, 1, 8, 0))
    pcts = [p["occupancy_pct"] for p in out["hourly_projections"]]
    assert len(pcts) == 24 and all(0 <= p <= 100 for p in pcts)
    assert f.metrics["test_mae_pct_points"] < f.metrics["baseline_seasonal_mae"]


def test_violation_classifier_thresholds():
    ev = FuzzyViolationEvaluator(speed_limit_kmph=10)
    assert ev.evaluate_violation(8, 0.9, 0.9)["severity_label"] == "Safe"
    big = ev.evaluate_violation(30, 0.9, 1.0)
    assert big["is_certified_citation"] and big["fine_amount"] > 0
    shaky = ev.evaluate_violation(30, 0.3, 1.0)
    assert not shaky["is_certified_citation"]       # unreliable measurement -> no fine
