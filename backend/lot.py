"""
Per-bay features for the fuzzy allocator and the genetic optimiser.

For every free bay we derive three inputs from the lot geometry and the live
camera state:

* walking distance (m) from the bay to the pedestrian gate (next to the entrance)
* aisle congestion (0-1): share of occupied bays along the aisle the bay opens onto
* accessibility (0-100): how much room there is to manoeuvre, from whether the
  neighbouring bays in the same column are occupied (both free = spacious)
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional

from soft_computing.fuzzy_allocation import FuzzySlotAllocator
from soft_computing.ga_optimizer import GeneticParkingOptimizer
from soft_computing.pso_router import ENTRANCE, PX_PER_M, PSORouteOptimizer

PEDESTRIAN_GATE = (ENTRANCE[0], ENTRANCE[1] - 10)

_router: Optional[PSORouteOptimizer] = None


def router() -> PSORouteOptimizer:
    global _router
    if _router is None:
        _router = PSORouteOptimizer()
    return _router


def bay_features(slots: List[Dict[str, Any]]) -> Dict[int, Dict[str, float]]:
    """slots: output of storage.list_slots() for the lot camera. Keyed by slot_index."""
    occupied = [int(s["slot_index"]) for s in slots if s["effective_status"] != "available"]
    return features_for(occupied, [int(s["slot_index"]) for s in slots])


def features_for(occupied: List[int], indices: List[int]) -> Dict[int, Dict[str, float]]:
    r = router()
    occ_set = set(occupied)
    load = r._aisle_load(occupied)
    pos = r.positions
    feats: Dict[int, Dict[str, float]] = {}
    for i in indices:
        if i >= len(pos):
            continue
        cx, cy = r.bay_center(i)
        aisle, _ = r.bay_access(i)
        x = pos[i][0]
        neighbours = [j for j in (i - 1, i + 1)
                      if 0 <= j < len(pos) and pos[j][0] == x and abs(pos[j][1] - pos[i][1]) < 60]
        busy_neighbours = sum(1 for j in neighbours if j in occ_set)
        free_sides = (2 - len(neighbours)) + (len(neighbours) - busy_neighbours)
        feats[i] = {
            "walking_distance_m": round(math.hypot(cx - PEDESTRIAN_GATE[0], cy - PEDESTRIAN_GATE[1]) / PX_PER_M, 1),
            "aisle_congestion": round(load.get(aisle, 0.0), 2),
            "accessibility": {0: 35.0, 1: 65.0, 2: 92.0}[free_sides],
            "aisle": aisle,
        }
    return feats


def make_scenarios(n: int = 60, seed: int = 1) -> List[Dict[str, Any]]:
    """Random lot states on the real Lot A geometry, used to tune the fuzzy allocator."""
    import numpy as np
    rng = np.random.default_rng(seed)
    total = len(router().positions)
    out = []
    for _ in range(n):
        occ_rate = rng.uniform(0.35, 0.92)
        occupied = [i for i in range(total) if rng.random() < occ_rate]
        free = [i for i in range(total) if i not in set(occupied)]
        if len(free) < 2:
            continue
        f = features_for(occupied, free)
        out.append({
            "dist": np.array([f[i]["walking_distance_m"] for i in free]),
            "cong": np.array([f[i]["aisle_congestion"] for i in free]),
            "room": np.array([f[i]["accessibility"] for i in free]),
            "size": float(rng.choice([1.0, 2.0, 2.0, 2.0, 3.0])),
        })
    return out


def rank_bays(allocator: FuzzySlotAllocator, slots: List[Dict[str, Any]], vehicle_type: str) -> List[Dict[str, Any]]:
    feats = bay_features(slots)
    ranked = []
    for s in slots:
        if s["effective_status"] != "available":
            continue
        f = feats.get(int(s["slot_index"]))
        if not f:
            continue
        score, reason = allocator.calculate_suitability(
            f["walking_distance_m"], f["aisle_congestion"], f["accessibility"], vehicle_type)
        ranked.append({
            "slot_id": s["id"], "slot_index": s["slot_index"], "bay": int(s["slot_index"]) + 1,
            "score": score, "reason": reason, **f,
        })
    ranked.sort(key=lambda b: (-b["score"], b["walking_distance_m"]))
    return ranked


def batch_allocate(allocator: FuzzySlotAllocator, ga: GeneticParkingOptimizer,
                   slots: List[Dict[str, Any]], vehicles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Assign several arriving vehicles at once with the GA, and compare with greedy first-come."""
    feats = bay_features(slots)
    free = [s for s in slots if s["effective_status"] == "available" and int(s["slot_index"]) in feats]
    for s in free:
        s["walking_distance_m"] = feats[int(s["slot_index"])]["walking_distance_m"]
    matrix = {}
    for v in vehicles:
        for s in free:
            f = feats[int(s["slot_index"])]
            score, _ = allocator.calculate_suitability(
                f["walking_distance_m"], f["aisle_congestion"], f["accessibility"], v["type"])
            matrix[(v["id"], int(s["id"]))] = score

    t0 = time.perf_counter()
    result = ga.optimize(vehicles=vehicles, available_slots=free, suitability_matrix=matrix)

    # Greedy baseline: each vehicle, in arrival order, takes its best remaining bay.
    taken, greedy = set(), []
    for v in vehicles[:len(free)]:
        best = max((s for s in free if s["id"] not in taken),
                   key=lambda s: ga.w1 * matrix[(v["id"], int(s["id"]))] - ga.w2 * s["walking_distance_m"])
        taken.add(best["id"])
        greedy.append(best)
    greedy_fitness = sum(ga.w1 * matrix[(v["id"], int(s["id"]))] - ga.w2 * s["walking_distance_m"]
                         for v, s in zip(vehicles, greedy))
    for a in result["allocations"]:
        a["bay"] = int(a["slot_index"]) + 1
    result["greedy_fitness"] = round(greedy_fitness, 2)
    result["greedy_allocations"] = [{"vehicle_id": v["id"], "bay": int(s["slot_index"]) + 1}
                                    for v, s in zip(vehicles, greedy)]
    result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return result
