"""
Parking bay occupancy from an overhead camera, using pixel counting.

How it works (per frame):
1. Grey-scale + slight blur, then adaptive thresholding. Cars produce many edges
   (windows, roof lines, shadows); empty asphalt produces very few.
2. Median blur removes salt-and-pepper noise, dilation thickens the edges.
3. For each calibrated bay rectangle we count the non-zero pixels. If the share of
   "edge" pixels is above ``occupied_ratio`` the bay is considered occupied.
4. Hysteresis: a bay only flips state after ``confirm_frames`` consecutive frames
   agree. This filters people walking past, shadows and compression flicker.

Bay rectangles come from ``config/parking_slots.json`` (see tools/slot_picker.py).
"""

from __future__ import annotations

import json
import os
from typing import Dict, List

import cv2
import numpy as np

# Colours used when drawing (BGR). Match the web UI palette.
FREE_BGR = (106, 158, 46)        # #2E9E6A
OCCUPIED_BGR = (58, 66, 210)     # #D2423A


def load_slot_config(path: str) -> Dict:
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("slot_width", 104)
    cfg.setdefault("slot_height", 44)
    return cfg


class ParkingSlotDetector:
    def __init__(self, slots_file: str, occupied_ratio: float = 0.17, confirm_frames: int = 3):
        if not os.path.exists(slots_file):
            raise FileNotFoundError(f"Slot calibration not found: {slots_file}")
        cfg = load_slot_config(slots_file)
        self.positions: List[List[int]] = cfg["positions"]
        self.width = int(cfg["slot_width"])
        self.height = int(cfg["slot_height"])
        self.threshold = int(occupied_ratio * self.width * self.height)
        self.confirm_frames = max(1, int(confirm_frames))
        self._stable: List[str] | None = None
        self._streak = [0] * len(self.positions)

    @property
    def slot_count(self) -> int:
        return len(self.positions)

    @staticmethod
    def preprocess(frame: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        blur = cv2.GaussianBlur(gray, (3, 3), 1)
        thresh = cv2.adaptiveThreshold(
            blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 16
        )
        median = cv2.medianBlur(thresh, 5)
        return cv2.dilate(median, np.ones((3, 3), np.uint8), iterations=1)

    def raw_statuses(self, frame: np.ndarray) -> tuple[list[str], list[int]]:
        processed = self.preprocess(frame)
        statuses, counts = [], []
        for x, y in self.positions:
            count = int(cv2.countNonZero(processed[y:y + self.height, x:x + self.width]))
            counts.append(count)
            statuses.append("filled" if count >= self.threshold else "empty")
        return statuses, counts

    def check_spaces(self, frame: np.ndarray) -> Dict:
        raw, counts = self.raw_statuses(frame)
        if self._stable is None:
            self._stable = list(raw)
        else:
            for i, status in enumerate(raw):
                if status == self._stable[i]:
                    self._streak[i] = 0
                    continue
                self._streak[i] += 1
                if self._streak[i] >= self.confirm_frames:
                    self._stable[i] = status
                    self._streak[i] = 0
        free = sum(1 for s in self._stable if s == "empty")
        return {
            "statuses": list(self._stable),
            "free": free,
            "total": len(self.positions),
            "counts": counts,
        }

    def draw_overlay(self, frame: np.ndarray, result: Dict) -> np.ndarray:
        out = frame.copy()
        tint = frame.copy()
        for i, (x, y) in enumerate(self.positions):
            if result["statuses"][i] == "empty":
                cv2.rectangle(tint, (x + 2, y + 2), (x + self.width - 2, y + self.height - 2), FREE_BGR, -1)
        out = cv2.addWeighted(tint, 0.45, out, 0.55, 0)
        for i, (x, y) in enumerate(self.positions):
            colour = FREE_BGR if result["statuses"][i] == "empty" else OCCUPIED_BGR
            cv2.rectangle(out, (x + 2, y + 2), (x + self.width - 2, y + self.height - 2), colour,
                          2 if colour == FREE_BGR else 1)
            cv2.putText(out, str(i + 1), (x + 6, y + 17), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                        (255, 255, 255), 1, cv2.LINE_AA)
        return out
