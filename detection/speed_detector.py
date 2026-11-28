"""
Vehicle speed estimation from a tracked centre point.

Method 1 - two lines ("tripwire")
    Two virtual lines are drawn across the lane a known real-world distance apart.
    The video time at which a vehicle's centre crosses each line is recorded (with
    sub-frame interpolation); speed = distance / (t2 - t1).

Method 2 - calibrated displacement (overhead cameras only)
    When the camera looks straight down, one pixel corresponds to the same distance
    everywhere in the frame (``px_per_meter``). If a track ends without crossing both
    lines, speed = distance travelled / time tracked, provided the vehicle was
    tracked for at least ``min_track_s`` and moved at least ``min_travel_m``.

Design notes
* Video time (frame_index / fps) is used, never the wall clock, so the result does
  not depend on how fast the computer runs the detector.
* A crossing is detected when the movement between two frames intersects the line,
  so fast vehicles that jump many pixels per frame are not missed.
* Lines are given as fractions of the frame (0-1) and can have any angle.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, float]
Line = Tuple[Point, Point]


def _side(line: Line, p: Point) -> float:
    (x1, y1), (x2, y2) = line
    return (x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1)


def _crossing_fraction(line: Line, a: Point, b: Point, margin: float = 20.0) -> Optional[float]:
    """Where along a->b (0..1) the movement crosses the line segment, or None."""
    da, db = _side(line, a), _side(line, b)
    if (da <= 0) == (db <= 0) or da == db:
        return None
    k = da / (da - db)
    px, py = a[0] + k * (b[0] - a[0]), a[1] + k * (b[1] - a[1])
    (x1, y1), (x2, y2) = line
    inside = (min(x1, x2) - margin <= px <= max(x1, x2) + margin and
              min(y1, y2) - margin <= py <= max(y1, y2) + margin)
    return k if inside else None


class SpeedDetector:
    def __init__(self, line1_frac: Sequence[float], line2_frac: Sequence[float],
                 distance_meters: float, frame_size: Tuple[int, int],
                 px_per_meter: Optional[float] = None, min_kmph: float = 1.0,
                 max_kmph: float = 150.0, min_track_s: float = 0.6, min_travel_m: float = 1.5):
        w, h = frame_size
        to_px = lambda f: ((f[0] * w, f[1] * h), (f[2] * w, f[3] * h))
        self.line1: Line = to_px(line1_frac)
        self.line2: Line = to_px(line2_frac)
        self.distance = float(distance_meters)
        self.px_per_meter = px_per_meter
        self.min_kmph, self.max_kmph = min_kmph, max_kmph
        self.min_track_s, self.min_travel_m = min_track_s, min_travel_m
        self._last: Dict[str, Tuple[float, Point]] = {}
        self._first: Dict[str, Tuple[float, Point]] = {}
        self._path_px: Dict[str, float] = {}
        self._times: Dict[str, Dict[int, float]] = {}
        self._done: set = set()

    def _accept(self, kmph: float) -> Optional[float]:
        return kmph if self.min_kmph <= kmph <= self.max_kmph else None

    def update(self, track_id, centroid: Point, t: float) -> Optional[float]:
        """Feed one observation; returns km/h when the two-line measurement completes."""
        key = str(track_id)
        prev = self._last.get(key)
        self._last[key] = (t, centroid)
        self._first.setdefault(key, (t, centroid))
        if prev is None or key in self._done:
            return None
        pt, pp = prev
        self._path_px[key] = self._path_px.get(key, 0.0) + math.dist(pp, centroid)

        times = self._times.setdefault(key, {})
        for idx, line in ((1, self.line1), (2, self.line2)):
            if idx not in times:
                k = _crossing_fraction(line, pp, centroid)
                if k is not None:
                    times[idx] = pt + k * (t - pt)          # sub-frame interpolation
        if 1 in times and 2 in times:
            self._done.add(key)
            dt = abs(times[2] - times[1])
            return self._accept(self.distance / dt * 3.6) if dt > 0 else None
        return None

    def forget(self, alive_ids) -> List[Tuple[str, float, str]]:
        """Drop tracks that ended. Returns displacement-method measurements for them:
        [(track_id, kmph, "displacement"), ...]."""
        keep = {str(i) for i in alive_ids}
        results = []
        for key in list(self._last):
            if key in keep:
                continue
            if key not in self._done and self.px_per_meter:
                (t0, _), (t1, _) = self._first[key], self._last[key]
                meters = self._path_px.get(key, 0.0) / self.px_per_meter
                if t1 - t0 >= self.min_track_s and meters >= self.min_travel_m:
                    kmph = self._accept(meters / (t1 - t0) * 3.6)
                    if kmph is not None:
                        results.append((key, kmph, "displacement"))
            for d in (self._last, self._first, self._path_px, self._times):
                d.pop(key, None)
            self._done.discard(key)
        return results
