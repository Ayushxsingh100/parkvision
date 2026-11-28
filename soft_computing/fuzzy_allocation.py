"""
Mamdani fuzzy inference for "how good is this free bay for this driver?".

Inputs (per bay)
    distance       walking distance to the pedestrian gate, 0-60 m
    congestion     share of occupied bays along the bay's aisle, 0-1
    accessibility  room to manoeuvre, 0-100 (from the neighbouring bays)
    vehicle_size   1 = two-wheeler, 2 = car, 3 = van / truck
Output
    suitability    0-100 (poor / acceptable / good / optimal)

Inference: trapezoidal membership functions, AND = min, OR = max, NOT = 1 - mu,
implication = min (clipping), aggregation = max, defuzzification = centroid.
Implemented with NumPy so a whole lot (dozens of bays) is scored in one pass;
this also makes it fast enough for the PSO tuner to evaluate thousands of times.

The membership boundaries can be tuned by soft_computing/pso_tuner.py.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import numpy as np

UNIVERSE = np.linspace(0.0, 100.0, 201)

DEFAULT_PARAMS: Dict[str, Any] = {
    "distance": {"near": [0, 0, 8, 18], "medium": [10, 20, 28, 38], "far": [30, 42, 60, 60]},
    "congestion": {"light": [0, 0, 0.3, 0.5], "moderate": [0.35, 0.55, 0.65, 0.8], "heavy": [0.65, 0.85, 1, 1]},
    "accessibility": {"constrained": [0, 0, 35, 55], "standard": [40, 55, 70, 85], "spacious": [70, 88, 100, 100]},
}
VEHICLE_SIZE = {"bike": 1.0, "car": 2.0, "truck": 3.0}
OUTPUT_SETS = {
    "poor": [0, 0, 15, 35], "acceptable": [25, 40, 50, 65],
    "good": [55, 65, 72, 85], "optimal": [75, 90, 100, 100],
}
# (description, consequent)
RULES = [
    ("close to the gate and the aisle is quiet", "optimal"),
    ("close to the gate, aisle moderately busy", "good"),
    ("close to the gate but the aisle is busy", "acceptable"),
    ("medium walk on a quiet aisle", "good"),
    ("medium walk, aisle moderately busy", "acceptable"),
    ("medium walk on a busy aisle", "poor"),
    ("long walk to the gate", "poor"),
    ("plenty of room to manoeuvre", "good"),
    ("tight bay for a large vehicle", "poor"),
    ("tight bay", "acceptable"),
    ("roomy bay for a large vehicle", "optimal"),
    ("short walk and an easy fit for a two-wheeler", "optimal"),
]


def trapmf(x: np.ndarray, abcd) -> np.ndarray:
    a, b, c, d = [float(v) for v in abcd]
    x = np.asarray(x, dtype=float)
    up = np.ones_like(x) if b <= a else np.clip((x - a) / (b - a), 0, 1)
    down = np.ones_like(x) if d <= c else np.clip((d - x) / (d - c), 0, 1)
    return np.minimum(up, down)


class FuzzySlotAllocator:
    def __init__(self, custom_params: Optional[Dict[str, Any]] = None):
        self.params = {k: dict(v) for k, v in DEFAULT_PARAMS.items()}
        for group in ("distance", "congestion", "accessibility"):
            if custom_params and isinstance(custom_params.get(group), dict):
                self.params[group].update(custom_params[group])
        self._out = {name: trapmf(UNIVERSE, abcd) for name, abcd in OUTPUT_SETS.items()}

    def _strengths(self, d, c, a, v) -> np.ndarray:
        P = self.params
        near, med, far = (trapmf(d, P["distance"][k]) for k in ("near", "medium", "far"))
        light, mod, heavy = (trapmf(c, P["congestion"][k]) for k in ("light", "moderate", "heavy"))
        tight, std, roomy = (trapmf(a, P["accessibility"][k]) for k in ("constrained", "standard", "spacious"))
        compact = trapmf(v, [1, 1, 1.4, 1.8])
        large = trapmf(v, [2.2, 2.6, 3, 3])
        not_large = 1 - large
        return np.stack([
            np.minimum(near, light),
            np.minimum(near, mod),
            np.minimum(near, heavy),
            np.minimum(med, light),
            np.minimum(med, mod),
            np.minimum(med, heavy),
            far,
            np.minimum(roomy, 1 - far),
            np.minimum(tight, large),
            np.minimum(tight, not_large),
            np.minimum(np.minimum(roomy, large), 1 - far),
            np.minimum(compact, near),
        ], axis=-1)                                   # (..., n_rules)

    def score_many(self, distance, congestion, accessibility, vehicle_size) -> Tuple[np.ndarray, np.ndarray]:
        """Vectorised scoring. Returns (scores 0-100, index of strongest rule) per bay."""
        d, c, a, v = np.broadcast_arrays(*(np.asarray(x, dtype=float) for x in
                                           (distance, congestion, accessibility, vehicle_size)))
        w = self._strengths(d, c, a, v)                                      # (n, R)
        cons = np.stack([self._out[r[1]] for r in RULES])                   # (R, U)
        clipped = np.minimum(w[..., None], cons)                            # (n, R, U)
        agg = clipped.max(axis=-2)                                          # (n, U)
        area = agg.sum(axis=-1)
        score = np.where(area > 1e-9, (agg * UNIVERSE).sum(axis=-1) / np.maximum(area, 1e-9), 50.0)
        return score, w.argmax(axis=-1)

    def calculate_suitability(self, walking_distance: float, congestion: float, accessibility: float,
                              vehicle_type: str = "car") -> Tuple[float, str]:
        score, rule = self.score_many([walking_distance], [congestion], [accessibility],
                                      [VEHICLE_SIZE.get(vehicle_type, 2.0)])
        return round(float(score[0]), 1), RULES[int(rule[0])][0].capitalize()

    def describe(self) -> Dict[str, Any]:
        return {"params": self.params, "output_sets": OUTPUT_SETS,
                "rules": [{"if": r[0], "then": r[1]} for r in RULES]}
