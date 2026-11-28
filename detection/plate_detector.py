"""
Licence-plate reading with EasyOCR (optionally after a YOLO plate detector).

Fixes over the first version:
* Only the lower part of the vehicle box is read (plates sit low on the car), and
  camera overlay regions (timestamps, "Camera 01" labels) can be masked out via
  ``ignore_regions``. The old version happily "read" CCTV overlay text such as
  CANERA01 and ANNKE as number plates.
* Text is only accepted if it looks like an Indian registration number
  (e.g. PB32AB1234, DL3CAB1234, 22BH1234AA), after fixing the usual OCR letter/digit
  confusions (O/0, I/1, B/8, S/5 ...).
"""

from __future__ import annotations

import re
from typing import Iterable, Optional, Sequence

import numpy as np

STATE_CODES = {
    "AN", "AP", "AR", "AS", "BR", "CG", "CH", "DD", "DL", "DN", "GA", "GJ", "HP", "HR", "JH",
    "JK", "KA", "KL", "LA", "LD", "MH", "ML", "MN", "MP", "MZ", "NL", "OD", "OR", "PB", "PY",
    "RJ", "SK", "TN", "TR", "TS", "UK", "UP", "WB",
}
STANDARD = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$")
BHARAT = re.compile(r"^(\d{2})BH(\d{4})([A-Z]{1,2})$")

TO_DIGIT = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2",
                          "B": "8", "S": "5", "G": "6", "T": "7"})
TO_ALPHA = str.maketrans({"0": "O", "1": "I", "2": "Z", "8": "B", "5": "S", "6": "G", "7": "T"})


def normalise_plate(text: str) -> Optional[str]:
    """Return a cleaned Indian plate string, or None if the text cannot be one."""
    raw = re.sub(r"[^A-Z0-9]", "", (text or "").upper())
    if not 8 <= len(raw) <= 11:
        return None
    if BHARAT.match(raw):
        return raw
    # Repair by position: 2 letters, 1-2 digits, 0-3 letters, 4 digits.
    for district_len in (2, 1):
        for series_len in (2, 1, 3, 0):
            if 2 + district_len + series_len + 4 != len(raw):
                continue
            state = raw[:2].translate(TO_ALPHA)
            district = raw[2:2 + district_len].translate(TO_DIGIT)
            series = raw[2 + district_len:2 + district_len + series_len].translate(TO_ALPHA)
            number = raw[-4:].translate(TO_DIGIT)
            candidate = state + district + series + number
            if state in STATE_CODES and STANDARD.match(candidate):
                return candidate
    return None


class PlateDetector:
    def __init__(self, model_path: Optional[str] = None,
                 ignore_regions: Iterable[Sequence[int]] = (), min_confidence: float = 0.35):
        import easyocr  # heavy import, only needed in live mode
        self.model = None
        if model_path:
            from ultralytics import YOLO
            self.model = YOLO(model_path)
        self.reader = easyocr.Reader(["en"], gpu=False, verbose=False)
        self.ignore_regions = [tuple(map(int, r)) for r in ignore_regions]
        self.min_confidence = min_confidence

    def _mask_overlays(self, frame: np.ndarray) -> np.ndarray:
        if not self.ignore_regions:
            return frame
        out = frame.copy()
        for x1, y1, x2, y2 in self.ignore_regions:
            out[y1:y2, x1:x2] = 0
        return out

    def detect_and_read(self, frame: np.ndarray, vehicle_box) -> Optional[str]:
        frame = self._mask_overlays(frame)
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in vehicle_box]
        x1, y1, x2, y2 = max(x1, 0), max(y1, 0), min(x2, w), min(y2, h)
        if x2 - x1 < 40 or y2 - y1 < 30:
            return None
        vehicle = frame[y1:y2, x1:x2]

        crop = None
        if self.model is not None:
            res = self.model(vehicle, verbose=False)[0]
            if len(res.boxes):
                px1, py1, px2, py2 = map(int, res.boxes.xyxy[0])
                crop = vehicle[max(py1, 0):py2, max(px1, 0):px2]
        if crop is None or crop.size == 0:
            crop = vehicle[int(vehicle.shape[0] * 0.45):, :]   # lower part of the car

        best = None
        for _, text, prob in self.reader.readtext(crop):
            plate = normalise_plate(text)
            if plate and prob >= self.min_confidence and (best is None or prob > best[1]):
                best = (plate, prob)
        return best[0] if best else None
