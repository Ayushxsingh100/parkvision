"""
Particle Swarm Optimisation that tunes the fuzzy allocator's membership boundaries.

What is being optimised?
    The fuzzy allocator should recommend the bay that actually costs a driver the
    least time. We do not have real driver data, so we use an explicit time model:

        cost(bay) = walk_m / 1.3 m/s                      (walking to the gate)
                  + 45 s * congestion^2                   (crawling down a busy aisle)
                  + manoeuvre_s(room) * size_factor       (fitting into the bay)

    For many simulated lot states (random occupancy patterns on the real Lot A
    geometry) we ask the fuzzy system for its top bay and measure the *regret*:
    the extra seconds compared with the truly cheapest free bay.

Loss = mean regret (seconds) + penalty for membership functions in the wrong order.

Decision vector (6 dims): near-distance upper edge, far-distance lower edge,
light-congestion upper edge, heavy-congestion lower edge, constrained-room upper
edge, spacious-room lower edge.

PSO: inertia w falling linearly 0.9 -> 0.4, c1 = c2 = 1.5, velocity clamped to 20 %
of the search range.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

import numpy as np

from soft_computing.fuzzy_allocation import VEHICLE_SIZE, FuzzySlotAllocator

LOWER = np.array([5.0, 22.0, 0.15, 0.50, 25.0, 60.0])
UPPER = np.array([22.0, 50.0, 0.55, 0.90, 60.0, 92.0])
MANOEUVRE_S = {35.0: 25.0, 65.0: 8.0, 92.0: 0.0}
SIZE_FACTOR = {1.0: 0.3, 2.0: 1.0, 3.0: 2.2}


def driver_cost(dist, cong, room, size) -> np.ndarray:
    man = np.vectorize(lambda r: MANOEUVRE_S.get(float(r), 10.0))(room)
    fac = np.vectorize(lambda s: SIZE_FACTOR.get(float(s), 1.0))(size)
    return np.asarray(dist) / 1.3 + 45.0 * np.asarray(cong) ** 2 + man * fac


def params_from_vector(x: np.ndarray) -> Dict[str, Any]:
    near_hi, far_lo, light_hi, heavy_lo, tight_hi, roomy_lo = [float(v) for v in x]
    mid = (near_hi + far_lo) / 2
    cmid = (light_hi + heavy_lo) / 2
    amid = (tight_hi + roomy_lo) / 2
    r = lambda v, n=1: round(v, n)
    return {
        "distance": {"near": [0, 0, r(near_hi * 0.6), r(near_hi)],
                     "medium": [r(near_hi * 0.7), r(mid - 4), r(mid + 4), r(far_lo + 4)],
                     "far": [r(far_lo - 6), r(far_lo + 6), 60, 60]},
        "congestion": {"light": [0, 0, r(light_hi * 0.6, 2), r(light_hi, 2)],
                       "moderate": [r(light_hi * 0.8, 2), r(cmid - 0.05, 2), r(cmid + 0.05, 2), r(heavy_lo + 0.1, 2)],
                       "heavy": [r(heavy_lo - 0.05, 2), r(heavy_lo + 0.1, 2), 1, 1]},
        "accessibility": {"constrained": [0, 0, r(tight_hi * 0.7), r(tight_hi)],
                          "standard": [r(tight_hi * 0.8), r(amid - 6), r(amid + 6), r(roomy_lo + 5)],
                          "spacious": [r(roomy_lo - 6), r(roomy_lo + 5), 100, 100]},
    }


class PSOTuner:
    def __init__(self, scenarios: List[Dict[str, np.ndarray]], num_particles: int = 20,
                 max_iterations: int = 25, seed: Optional[int] = 0):
        """scenarios: list of dicts with arrays dist, cong, room for the free bays and a scalar size."""
        self.scenarios = scenarios
        self.n = num_particles
        self.iters = max_iterations
        self.rng = np.random.default_rng(seed)
        for s in self.scenarios:
            s["cost"] = driver_cost(s["dist"], s["cong"], s["room"], np.full_like(s["dist"], s["size"]))

    def regret(self, params: Dict[str, Any]) -> float:
        fis = FuzzySlotAllocator(params)
        total = 0.0
        for s in self.scenarios:
            score, _ = fis.score_many(s["dist"], s["cong"], s["room"], s["size"])
            pick = int(np.argmax(score - 1e-3 * s["dist"]))   # tie-break: shorter walk
            total += s["cost"][pick] - s["cost"].min()
        return total / len(self.scenarios)

    def _loss(self, x: np.ndarray) -> float:
        penalty = 0.0
        if x[0] + 5 > x[1]:
            penalty += (x[0] + 5 - x[1]) * 3
        if x[2] + 0.1 > x[3]:
            penalty += (x[2] + 0.1 - x[3]) * 30
        if x[4] + 10 > x[5]:
            penalty += (x[4] + 10 - x[5]) * 1
        return self.regret(params_from_vector(x)) + penalty

    def run(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        X = self.rng.uniform(LOWER, UPPER, (self.n, len(LOWER)))
        X[0] = [18, 30, 0.5, 0.65, 55, 70]          # the hand-set defaults as one particle
        V = np.zeros_like(X)
        pbest, pval = X.copy(), np.array([self._loss(x) for x in X])
        g = int(np.argmin(pval))
        gbest, gval = pbest[g].copy(), float(pval[g])
        baseline = float(pval[0])
        curve = [round(gval, 3)]
        vmax = (UPPER - LOWER) * 0.2
        for it in range(self.iters):
            w = 0.9 - 0.5 * it / max(1, self.iters - 1)
            r1, r2 = self.rng.random((2, *X.shape))
            V = np.clip(w * V + 1.5 * r1 * (pbest - X) + 1.5 * r2 * (gbest - X), -vmax, vmax)
            X = np.clip(X + V, LOWER, UPPER)
            for i, x in enumerate(X):
                val = self._loss(x)
                if val < pval[i]:
                    pval[i], pbest[i] = val, x.copy()
                    if val < gval:
                        gval, gbest = val, x.copy()
            curve.append(round(gval, 3))
        return {
            "best_loss": round(gval, 3),
            "baseline_loss": round(baseline, 3),
            "loss_meaning": "mean extra seconds a driver loses versus the truly best free bay",
            "convergence_curve": curve,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
            "scenarios": len(self.scenarios),
            "optimized_parameters": params_from_vector(gbest),
        }

    def save_optimized_config(self, output_path: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        res = self.run()
        cfg = dict(res["optimized_parameters"])
        cfg.update(extra or {})
        cfg["_tuning"] = {k: res[k] for k in ("best_loss", "baseline_loss", "loss_meaning", "scenarios")}
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        res["optimized_parameters"] = cfg
        return res
