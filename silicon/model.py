"""
Bit-exact Python model of the bay-occupancy chip (silicon/rtl/bay_engine.v).

The model is the bridge between software and hardware:
* it is checked against the real software detector (detection/parking_slot_detector.py)
  - same bay rectangles, same threshold, same 3-frame hysteresis;
* the RTL is checked against it cycle-by-cycle in simulation;
* it computes the golden built-in self-test (BIST) signature baked into the chip.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NO_BAY = None

# Built-in self-test constants (shared with the RTL through the generated header)
LFSR_SEED = 0xACE1_2468
LFSR_TAPS = 0x8020_0003          # Galois LFSR, x^32 + x^22 + x^2 + x + 1
MISR_SEED = 0xFFFF_FFFF
MISR_POLY = 0x0440_0007          # CRC-style feedback for the signature register
BIST_FRAMES = 4                  # several frames, so the 3-frame hysteresis is exercised


@dataclass
class Geometry:
    width: int
    height: int
    bay_w: int
    bay_h: int
    cols: List[int]              # left x of each bay column
    rows: List[int]              # top y of each bay row
    rom: Dict[Tuple[int, int], int]   # (col, row) -> bay index
    num_bays: int
    threshold: int               # occupied if count >= threshold
    confirm_frames: int = 3

    @property
    def cnt_bits(self) -> int:
        return max(1, math.ceil(math.log2(self.bay_w * self.bay_h + 1)))

    @property
    def id_bits(self) -> int:
        return max(1, math.ceil(math.log2(self.num_bays + 1)))

    @property
    def x_bits(self) -> int:
        return max(1, math.ceil(math.log2(self.width)))

    @property
    def y_bits(self) -> int:
        return max(1, math.ceil(math.log2(self.height)))

    @property
    def bist_threshold(self) -> int:
        # BIST pixels are ones 25 % of the time, so counts straddle this value
        return (self.bay_w * self.bay_h) // 4


def load_geometry(path: Optional[str] = None, occupied_ratio: float = 0.17) -> Geometry:
    path = path or os.path.join(ROOT, "config", "parking_slots.json")
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    pos = [tuple(p) for p in cfg["positions"]]
    bw, bh = int(cfg["slot_width"]), int(cfg["slot_height"])
    cols = sorted({x for x, _ in pos})
    rows = sorted({y for _, y in pos})
    for a, b in zip(cols, cols[1:]):
        assert b >= a + bw, "bay columns overlap; the chip needs a column/row grid"
    for a, b in zip(rows, rows[1:]):
        assert b >= a + bh, "bay rows overlap; the chip needs a column/row grid"
    rom = {(cols.index(x), rows.index(y)): i for i, (x, y) in enumerate(pos)}
    w, h = cfg.get("image_size", [1100, 720])
    return Geometry(int(w), int(h), bw, bh, cols, rows, rom, len(pos),
                    int(occupied_ratio * bw * bh))


def bay_index_map(g: Geometry) -> np.ndarray:
    """H x W array: bay index of every pixel, -1 outside bays (what col_of/row_of/bay_of compute)."""
    m = np.full((g.height, g.width), -1, dtype=np.int32)
    for (c, r), i in g.rom.items():
        x, y = g.cols[c], g.rows[r]
        m[y:y + g.bay_h, x:x + g.bay_w] = i
    return m


class HardwareModel:
    """Frame-level behaviour of the chip: count, threshold, hysteresis."""

    def __init__(self, g: Geometry, threshold: Optional[int] = None):
        self.g = g
        self.threshold = g.threshold if threshold is None else threshold
        self.bmap = bay_index_map(g)
        self.stable = np.zeros(g.num_bays, dtype=bool)   # True = occupied
        self.streak = np.zeros(g.num_bays, dtype=np.int32)
        self.first = True

    def counts(self, mask: np.ndarray) -> np.ndarray:
        """mask: H x W, non-zero = edge pixel."""
        sel = (mask != 0) & (self.bmap >= 0)
        return np.bincount(self.bmap[sel], minlength=self.g.num_bays)

    def step(self, mask: np.ndarray) -> Dict:
        cnt = self.counts(mask)
        raw = cnt >= self.threshold
        if self.first:
            self.stable[:] = raw
            self.streak[:] = 0
            self.first = False
        else:
            same = raw == self.stable
            self.streak[same] = 0
            self.streak[~same] += 1
            flip = self.streak >= self.g.confirm_frames
            self.stable[flip] = raw[flip]
            self.streak[flip] = 0
        return {"counts": cnt, "raw": raw.copy(), "occupied": self.stable.copy(),
                "free": int((~self.stable).sum())}


# ------------------------------------------------------------------ BIST

def lfsr_step(s: int) -> int:
    """32-bit Galois LFSR, shift right (matches the RTL)."""
    lsb = s & 1
    s >>= 1
    if lsb:
        s ^= LFSR_TAPS
    return s


def bist_frames(g: Geometry) -> List[np.ndarray]:
    """The pseudo-random test frames the chip generates for itself (1 = edge pixel).
    One LFSR runs continuously across all frames; each frame has a different
    density of ones so that every counter bit toggles and the hysteresis flips."""
    n = g.width * g.height
    out = np.empty(n * BIST_FRAMES, dtype=np.uint8)
    s = LFSR_SEED
    taps = LFSR_TAPS
    for i in range(n * BIST_FRAMES):
        k = i // n
        if k == 0:
            out[i] = 1 if (s & 0xF) == 0xF else 0              # 6 % ones
        elif k == 1:
            out[i] = 1 if s & 0xF else 0                       # 94 % ones
        elif k == 2:
            out[i] = s & 1                                     # 50 % ones
        else:
            out[i] = s & (s >> 1) & 1                          # 25 % ones
        s = (s >> 1) ^ taps if s & 1 else s >> 1
    return [out[k * n:(k + 1) * n].reshape(g.height, g.width) for k in range(BIST_FRAMES)]


def misr_update(sig: int, data: int) -> int:
    msb = (sig >> 31) & 1
    sig = (sig << 1) & 0xFFFF_FFFF
    if msb:
        sig ^= MISR_POLY
    return sig ^ (data & 0xFFFF_FFFF)


def sweep_signature(g: Geometry, counts: np.ndarray, raw: np.ndarray, stable: np.ndarray,
                    sig: int = MISR_SEED) -> int:
    """Signature compacted during the end-of-frame sweep: {count, raw, stable} per bay."""
    for i in range(g.num_bays):
        word = (int(counts[i]) << 2) | (int(raw[i]) << 1) | int(stable[i])
        sig = misr_update(sig, word)
    return sig


def bist_golden(g: Geometry) -> int:
    m = HardwareModel(g, threshold=g.bist_threshold)
    sig = MISR_SEED
    for frame in bist_frames(g):
        r = m.step(frame)
        sig = sweep_signature(g, r["counts"], r["raw"], r["occupied"], sig)
    return sig
