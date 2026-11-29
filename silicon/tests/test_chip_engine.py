"""The bay_engine chip as the parking system's bay detector must match the software."""

import os
import shutil

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SLOTS = os.path.join(ROOT, "config", "parking_slots.json")
VIDEO = os.path.join(ROOT, "videos", "parking_lot.mp4")

needs_chip = pytest.mark.skipif(not (shutil.which("verilator") and shutil.which("g++")),
                                reason="verilator and g++ are needed to build the chip")


@needs_chip
def test_chip_detector_matches_python_on_video():
    cv2 = pytest.importorskip("cv2")
    from detection.parking_slot_detector import ParkingSlotDetector
    from silicon.chip_engine import ChipBayDetector

    if not os.path.exists(VIDEO):
        pytest.skip("parking video not present")
    chip, py = ChipBayDetector(SLOTS), ParkingSlotDetector(SLOTS)
    assert chip.self_test_signature is not None
    cap = cv2.VideoCapture(VIDEO)
    for _ in range(30):
        ok, frame = cap.read()
        assert ok
        a, b = py.check_spaces(frame), chip.check_spaces(frame)
        assert a["statuses"] == b["statuses"]
        assert a["free"] == b["free"]
    cap.release()
    assert chip.stats()["chip_clock_cycles"] > 30 * chip.n_pixels


@needs_chip
def test_lot_processor_uses_chip_when_asked(monkeypatch):
    pytest.importorskip("cv2")
    monkeypatch.setenv("PARKVISION_BAY_ENGINE", "chip")
    from backend.vision import LotProcessor
    proc = LotProcessor({"id": "cam2", "type": "lot", "slots_file": "config/parking_slots.json"})
    assert proc.engine == "chip"


def test_python_engine_selectable(monkeypatch):
    pytest.importorskip("cv2")
    monkeypatch.setenv("PARKVISION_BAY_ENGINE", "python")
    from backend.vision import LotProcessor
    proc = LotProcessor({"id": "cam2", "type": "lot", "slots_file": "config/parking_slots.json"})
    assert proc.engine == "python"


def test_demo_timeline_was_produced_by_the_chip():
    import json
    from backend.config import Config
    with open(Config.DEMO_TIMELINE, encoding="utf-8") as f:
        lot = next(c for c in json.load(f)["cameras"].values() if c["type"] == "lot")
    eng = lot["bay_engine"]
    assert eng["engine"] == "chip"
    assert eng["mismatches_vs_software"] == 0
    assert eng["bay_checks"] == eng["frames"] * 69
