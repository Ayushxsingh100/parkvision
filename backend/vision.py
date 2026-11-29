"""
Per-camera computer-vision processors.

The same classes are used by
* ``backend/pipeline_live.py``  - real-time processing inside the web server, and
* ``tools/precompute_demo.py``  - offline processing that produces the demo assets.

This module imports OpenCV / YOLO / DeepSORT, so it is only loaded in live mode or
by the precompute tool, never by the lightweight demo server.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from backend.config import ROOT_DIR, Config
from detection.parking_slot_detector import ParkingSlotDetector
from detection.speed_detector import SpeedDetector
from soft_computing.violation_evaluator import FuzzyViolationEvaluator

INK = (43, 39, 35)            # asphalt #23272B
WHITE = (255, 255, 255)
SIGN_BLUE = (191, 95, 31)     # #1F5FBF
KERB_YELLOW = (48, 194, 242)  # #F2C230
BRAKE_RED = (58, 66, 210)     # #D2423A


def resolve(path: str) -> str:
    return path if os.path.isabs(path) else os.path.join(ROOT_DIR, path)


@dataclass
class FrameResult:
    annotated: np.ndarray
    stats: Dict[str, Any]
    events: List[Dict[str, Any]] = field(default_factory=list)
    slot_statuses: Optional[List[str]] = None


def _label(img, text, org, bg, fg=WHITE, scale=0.5):
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    x, y = org
    cv2.rectangle(img, (x, y - th - 8), (x + tw + 10, y + base - 2), bg, -1)
    cv2.putText(img, text, (x + 5, y - 4), cv2.FONT_HERSHEY_SIMPLEX, scale, fg, 1, cv2.LINE_AA)


class LaneProcessor:
    """Vehicle detection + tracking + two-line speed measurement (+ optional OCR)."""

    def __init__(self, cam: Dict[str, Any], frame_size, vehicle_detector=None, plate_detector=None):
        from detection.tracker import Tracker
        from detection.vehicle_detector import VehicleDetector

        self.cam = cam
        self.detector = vehicle_detector or VehicleDetector(
            resolve(cam.get("detector_model", Config.VEHICLE_MODEL_PATH)),
            conf=float(cam.get("detector_confidence", 0.35)))
        self.tracker = Tracker(max_age=20, n_init=2)
        self.speed = SpeedDetector(cam["speed_line1"], cam["speed_line2"],
                                   cam["speed_line_distance_m"], frame_size,
                                   px_per_meter=cam.get("px_per_meter"))
        self.evaluator = FuzzyViolationEvaluator(speed_limit_kmph=Config.SPEED_LIMIT_KMPH)
        self.plates = plate_detector
        self.speeds: Dict[str, float] = {}
        self.seen_ids: set = set()

    def _event(self, tid: str, kmph: float, method: str, frame, box) -> Dict[str, Any]:
        self.speeds[tid] = kmph
        verdict = self.evaluator.evaluate_violation(kmph, track_confidence=0.9, trajectory_consistency=0.9)
        plate = None
        if self.plates is not None and box is not None and verdict["severity_label"] != "Safe":
            plate = self.plates.detect_and_read(frame, box)
        return {
            "type": "speed", "track_id": tid, "speed": round(kmph, 1), "method": method, "plate": plate,
            "severity": verdict["severity_label"], "fine": verdict["fine_amount"],
            "confidence": verdict["evidentiary_confidence"],
            "certified": verdict["is_certified_citation"], "message": verdict["advisory_message"],
        }

    def process(self, frame: np.ndarray, t: float) -> FrameResult:
        detections = self.detector.detect(frame)
        ds_input = [([x1, y1, x2 - x1, y2 - y1], conf, cls) for (x1, y1, x2, y2), conf, cls in detections]
        tracks = self.tracker.update(ds_input, frame)

        out = frame.copy()
        events: List[Dict[str, Any]] = []
        active = []
        alive = [str(tr.track_id) for tr in tracks if not tr.is_deleted()]
        for track in tracks:
            if not track.is_confirmed() or track.time_since_update > 1:
                continue
            tid = str(track.track_id)
            active.append(tid)
            self.seen_ids.add(tid)
            x1, y1, x2, y2 = map(int, track.to_ltrb())
            centre = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

            kmph = self.speed.update(tid, centre, t)
            if kmph is not None:
                events.append(self._event(tid, kmph, "two-line", frame, (x1, y1, x2, y2)))

            measured = self.speeds.get(tid)
            over = measured is not None and measured > Config.SPEED_LIMIT_KMPH
            colour = BRAKE_RED if over else SIGN_BLUE
            cv2.rectangle(out, (x1, y1), (x2, y2), colour, 2)
            text = f"#{tid}" + (f"  {measured:.0f} km/h" if measured is not None else "")
            _label(out, text, (x1, max(18, y1)), colour)
        for tid, kmph, method in self.speed.forget(alive):
            events.append(self._event(tid, kmph, method, frame, None))

        for line, name in ((self.speed.line1, "A"), (self.speed.line2, "B")):
            p1 = tuple(int(v) for v in line[0])
            p2 = tuple(int(v) for v in line[1])
            cv2.line(out, p1, p2, KERB_YELLOW, 2, cv2.LINE_AA)
            _label(out, f"Line {name}", (p1[0], p1[1] - 2), KERB_YELLOW, fg=INK, scale=0.45)

        return FrameResult(out, {"vehicles_in_view": len(active),
                                 "vehicles_seen": len(self.seen_ids)}, events)


class LotProcessor:
    """Bay occupancy via pixel counting with hysteresis.

    The counting can run on the bay_engine chip (the Verilog design in silicon/,
    simulated cycle by cycle) or in Python; both give identical results.
    Choose with "engine" in cameras.json or PARKVISION_BAY_ENGINE (chip|python|auto).
    """

    def __init__(self, cam: Dict[str, Any]):
        self.cam = cam
        slots = resolve(cam.get("slots_file", "config/parking_slots.json"))
        engine = os.getenv("PARKVISION_BAY_ENGINE") or cam.get("engine", "auto")
        try:
            from silicon.chip_engine import make_bay_detector
            self.detector = make_bay_detector(slots, engine)
        except ImportError:
            self.detector = ParkingSlotDetector(slots)
            self.detector.engine = "python"
        self.engine = getattr(self.detector, "engine", "python")

    def process(self, frame: np.ndarray, t: float) -> FrameResult:
        result = self.detector.check_spaces(frame)
        out = self.detector.draw_overlay(frame, result)
        _label(out, f"{result['free']} of {result['total']} bays free", (16, 34), INK, scale=0.7)
        return FrameResult(out, {"free": result["free"], "total": result["total"],
                                 "engine": self.engine},
                           slot_statuses=result["statuses"])
