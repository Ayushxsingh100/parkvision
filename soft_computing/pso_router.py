"""
Route guidance from the entrance to a bay with Particle Swarm Optimisation (PSO).

Problem
-------
Find a short, smooth driving path from the entrance to the chosen bay that stays
on drivable aisles and avoids busy aisles.

Encoding: each particle is K intermediate waypoints (x1, y1, ..., xK, yK).
Cost (lower is better), evaluated on points sampled every few pixels along the
whole polyline, not only at the waypoints:

    J = length + w_off * off_road_px + w_busy * congestion + w_turn * sharp_turns

* off_road_px: sampled points that are not on an aisle (driving through parked cars)
* congestion:  time spent in aisles lined with many occupied bays
* sharp_turns: sum of (1 - cos angle) at every waypoint

Velocity update with linearly decreasing inertia (w: 0.9 -> 0.4), c1 = c2 = 1.5.
A few particles are seeded with simple L-shaped routes; the rest start random.
The geometry matches config/parking_slots.json (Lot A, 1100 x 720 px).
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLOTS_FILE = os.path.join(ROOT, "config", "parking_slots.json")

# Drivable aisles (x1, y1, x2, y2) in image pixels, measured on carParkImg.png.
AISLES = {
    "west":    (0, 0, 44, 700),
    "aisle_1": (268, 0, 399, 720),
    "aisle_2": (623, 0, 749, 720),
    "east":    (1014, 0, 1100, 720),
    "north":   (0, 0, 1100, 30),
}
# Which aisle each bay column opens onto, keyed by the column's left x coordinate.
COLUMN_ACCESS = {47: ("west", 44), 158: ("aisle_1", 268), 402: ("aisle_1", 399),
                 513: ("aisle_2", 623), 751: ("aisle_2", 749), 906: ("east", 1014)}
ENTRANCE = (333.0, 715.0)
PX_PER_M = 23.0      # a 4.6 m car is about 107 px long in this view


class PSORouteOptimizer:
    def __init__(self, slots_file: str = SLOTS_FILE, num_particles: int = 30,
                 max_iter: int = 60, num_waypoints: int = 4):
        with open(slots_file, encoding="utf-8") as f:
            cfg = json.load(f)
        self.positions: List[Tuple[int, int]] = [tuple(p) for p in cfg["positions"]]
        self.slot_w, self.slot_h = cfg["slot_width"], cfg["slot_height"]
        self.width, self.height = cfg["image_size"]
        self.num_particles = num_particles
        self.max_iter = max_iter
        self.k = num_waypoints

    # ------------------------------------------------------------ geometry
    def bay_center(self, idx: int) -> Tuple[float, float]:
        x, y = self.positions[idx]
        return x + self.slot_w / 2, y + self.slot_h / 2

    def bay_access(self, idx: int) -> Tuple[str, Tuple[float, float]]:
        x, _ = self.positions[idx]
        col = min(COLUMN_ACCESS, key=lambda cx: abs(cx - x))
        aisle, ax = COLUMN_ACCESS[col]
        cy = self.bay_center(idx)[1]
        # stand a few px inside the aisle
        inset = 14 if ax in (268, 623, 1014) else -14
        return aisle, (ax + inset, cy)

    def _aisle_of_bay(self, idx: int) -> str:
        return self.bay_access(idx)[0]

    @staticmethod
    def _on_road(pts: np.ndarray) -> np.ndarray:
        ok = np.zeros(len(pts), dtype=bool)
        for x1, y1, x2, y2 in AISLES.values():
            ok |= (pts[:, 0] >= x1) & (pts[:, 0] <= x2) & (pts[:, 1] >= y1) & (pts[:, 1] <= y2)
        return ok

    @staticmethod
    def _sample(poly: np.ndarray, step: float = 6.0) -> np.ndarray:
        out = []
        for a, b in zip(poly[:-1], poly[1:]):
            n = max(2, int(np.linalg.norm(b - a) / step))
            out.append(a + (b - a) * np.linspace(0, 1, n, endpoint=False)[:, None])
        out.append(poly[-1:])
        return np.vstack(out)

    def _aisle_load(self, occupied: Sequence[int]) -> Dict[str, float]:
        """Share of occupied bays along each aisle (0..1)."""
        totals: Dict[str, int] = {}
        busy: Dict[str, int] = {}
        occ = set(occupied)
        for i in range(len(self.positions)):
            a = self._aisle_of_bay(i)
            totals[a] = totals.get(a, 0) + 1
            busy[a] = busy.get(a, 0) + (1 if i in occ else 0)
        return {a: busy.get(a, 0) / totals[a] for a in totals}

    # ----------------------------------------------------------------- cost
    def _cost(self, particle: np.ndarray, start, goal, load: Dict[str, float]) -> float:
        poly = np.vstack([start, particle.reshape(self.k, 2), goal])
        seg = np.diff(poly, axis=0)
        length = float(np.sum(np.linalg.norm(seg, axis=1)))
        pts = self._sample(poly)
        off_road = float(np.count_nonzero(~self._on_road(pts))) * 6.0

        congestion = 0.0
        for name, (x1, y1, x2, y2) in AISLES.items():
            inside = (pts[:, 0] >= x1) & (pts[:, 0] <= x2) & (pts[:, 1] >= y1) & (pts[:, 1] <= y2)
            congestion += float(np.count_nonzero(inside)) * 6.0 * load.get(name, 0.0)

        turns = 0.0
        for a, b in zip(seg[:-1], seg[1:]):
            na, nb = np.linalg.norm(a), np.linalg.norm(b)
            if na > 1e-3 and nb > 1e-3:
                turns += 1.0 - float(np.clip(np.dot(a, b) / (na * nb), -1, 1))
        return length + 25.0 * off_road + 0.6 * congestion + 40.0 * turns

    def _seeds(self, start, goal) -> List[np.ndarray]:
        """L-shaped and via-north-aisle routes used to seed part of the swarm."""
        sx, sy = start
        gx, gy = goal
        north_y = 15.0
        candidates = [
            [(sx, (sy + gy) / 2), (sx, gy), ((sx + gx) / 2, gy), (gx, gy)],
            [(sx, sy - 100), (sx, north_y), (gx, north_y), (gx, (north_y + gy) / 2)],
        ]
        return [np.array(c, dtype=float).flatten() for c in candidates]

    # ------------------------------------------------------------------ api
    def compute_route(self, slot_index: int, occupied_slot_indices: Optional[Sequence[int]] = None,
                      seed: Optional[int] = None) -> Dict[str, Any]:
        if not 0 <= slot_index < len(self.positions):
            raise ValueError(f"slot_index must be between 0 and {len(self.positions) - 1}")
        rng = np.random.default_rng(seed if seed is not None else slot_index)
        occupied = [i for i in (occupied_slot_indices or []) if i != slot_index]
        load = self._aisle_load(occupied)
        aisle, access = self.bay_access(slot_index)
        start, goal = np.array(ENTRANCE), np.array(access)

        dim = self.k * 2
        lb = np.tile([0.0, 0.0], self.k)
        ub = np.tile([float(self.width), float(self.height)], self.k)
        pos = rng.uniform(lb, ub, (self.num_particles, dim))
        for i, s in enumerate(self._seeds(start, goal)):
            pos[i] = s
        vel = rng.uniform(-30, 30, (self.num_particles, dim))
        pbest = pos.copy()
        pbest_cost = np.array([self._cost(p, start, goal, load) for p in pos])
        g = int(np.argmin(pbest_cost))
        gbest, gbest_cost = pbest[g].copy(), float(pbest_cost[g])
        history = [round(gbest_cost, 1)]

        c1 = c2 = 1.5
        vmax = (ub - lb) * 0.2
        for it in range(self.max_iter):
            w = 0.9 - 0.5 * it / max(1, self.max_iter - 1)
            r1, r2 = rng.random((2, self.num_particles, dim))
            vel = np.clip(w * vel + c1 * r1 * (pbest - pos) + c2 * r2 * (gbest - pos), -vmax, vmax)
            pos = np.clip(pos + vel, lb, ub)
            for i in range(self.num_particles):
                c = self._cost(pos[i], start, goal, load)
                if c < pbest_cost[i]:
                    pbest_cost[i], pbest[i] = c, pos[i].copy()
                    if c < gbest_cost:
                        gbest_cost, gbest = c, pos[i].copy()
            history.append(round(gbest_cost, 1))

        raw = np.vstack([start, gbest.reshape(self.k, 2), goal, self.bay_center(slot_index)])
        poly = _simplify(raw)
        off = lambda p: int(np.count_nonzero(~self._on_road(self._sample(p[:-1]))))
        if off(poly) > off(raw):        # simplifying must never cut a corner over an island
            poly = raw
        length_px = float(np.sum(np.linalg.norm(np.diff(poly, axis=0), axis=1)))
        meters = round(length_px / PX_PER_M, 1)
        off_road = int(np.count_nonzero(~self._on_road(self._sample(poly[:-1]))))
        return {
            "slot_index": slot_index,
            "bay_number": slot_index + 1,
            "aisle": aisle,
            "waypoints": [{"x": round(float(x), 1), "y": round(float(y), 1)} for x, y in poly],
            "svg_path": "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in poly),
            "distance_m": meters,
            "drive_time_s": max(5, int(round(meters / (10 / 3.6)))),   # 10 km/h in the lot
            "cost": round(gbest_cost, 1),
            "convergence": history,
            "off_road_samples": off_road,
            "directions": _directions(poly, slot_index, aisle),
            "canvas": {"width": self.width, "height": self.height},
        }


def _simplify(poly: np.ndarray, tol: float = 8.0) -> np.ndarray:
    """Drop near-duplicate and collinear points so the route reads cleanly."""
    pts = [poly[0]]
    for p in poly[1:]:
        if np.linalg.norm(p - pts[-1]) > tol:
            pts.append(p)
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        a, b = pts[i] - out[-1], pts[i + 1] - pts[i]
        cross = abs(a[0] * b[1] - a[1] * b[0]) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9)
        if cross > 0.05:
            out.append(pts[i])
    out.append(pts[-1])
    return np.array(out)


def _directions(poly: np.ndarray, slot_index: int, aisle: str) -> List[str]:
    names = {"west": "the west aisle", "aisle_1": "aisle 1", "aisle_2": "aisle 2",
             "east": "the east aisle", "north": "the top cross-aisle"}
    steps = ["Enter at the south gate into aisle 1."]
    uses_north = any(p[1] < 40 for p in poly)
    if uses_north and aisle != "aisle_1":
        steps.append("Drive north to the end of aisle 1 and turn onto the top cross-aisle.")
        steps.append(f"Turn into {names[aisle]} and drive south.")
    elif aisle != "aisle_1":
        steps.append(f"Follow the route into {names[aisle]}.")
    else:
        steps.append("Continue north along aisle 1.")
    # Which side is the bay on? Cross product of the driving direction (last aisle
    # segment) and the direction to the bay. Image y points down, so cross > 0 = right.
    heading = poly[-2] - poly[-3] if len(poly) >= 3 else poly[-2] - poly[0]
    to_bay = poly[-1] - poly[-2]
    cross = heading[0] * to_bay[1] - heading[1] * to_bay[0]
    side = "right" if cross > 0 else "left"
    steps.append(f"Bay {slot_index + 1} is on your {side}.")
    return steps
