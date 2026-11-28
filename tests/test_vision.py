"""Computer-vision checks. Need requirements-live.txt (OpenCV); skipped otherwise."""
import os

import pytest

cv2 = pytest.importorskip("cv2")

from detection.parking_slot_detector import ParkingSlotDetector  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Ground truth for carParkImg.png, checked by eye: the bays that are empty.
EMPTY_BAYS = {7, 20, 23, 27, 34, 40, 43, 44, 52, 53, 55, 57, 59, 66, 67}


def test_bay_detection_on_reference_image_is_exact():
    det = ParkingSlotDetector(os.path.join(ROOT, "config", "parking_slots.json"))
    statuses, _ = det.raw_statuses(cv2.imread(os.path.join(ROOT, "carParkImg.png")))
    predicted_empty = {i + 1 for i, s in enumerate(statuses) if s == "empty"}
    assert det.slot_count == 69
    assert predicted_empty == EMPTY_BAYS


def test_hysteresis_ignores_a_single_flickering_frame():
    det = ParkingSlotDetector(os.path.join(ROOT, "config", "parking_slots.json"), confirm_frames=3)
    img = cv2.imread(os.path.join(ROOT, "carParkImg.png"))
    before = det.check_spaces(img)["statuses"][6]           # bay 7 is empty
    flicker = img.copy()
    x, y = det.positions[6]
    flicker[y:y + 44, x:x + 104] = cv2.randu(flicker[y:y + 44, x:x + 104].copy(), 0, 255)
    assert det.check_spaces(flicker)["statuses"][6] == before   # one noisy frame: no change
