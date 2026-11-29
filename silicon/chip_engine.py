"""
ChipBayDetector: run the parking system's bay detection on the bay_engine chip.

The chip's RTL (silicon/rtl/bay_engine.v) is compiled with Verilator into a shared
library; this module drives its pins cycle by cycle through a small C API. It has
the same interface as detection.parking_slot_detector.ParkingSlotDetector, so the
camera pipeline can switch engines with one setting:

    cameras.json   "engine": "chip"        or   PARKVISION_BAY_ENGINE=chip|python

Division of work (as it would be in a real smart camera):
  image signal processing  (grey, blur, adaptive threshold, dilation) - software / ISP
  bay counting, threshold, 3-frame hysteresis                          - the chip

Build the library once (needs verilator and a C++ compiler):
    python -m silicon.chip_engine --build
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from typing import Dict, Optional

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD_DIR = os.path.join(HERE, "build", "chiplib")
LIB_PATH = os.path.join(BUILD_DIR, "libbay_engine_chip.so")


class ChipUnavailable(RuntimeError):
    pass


def build_library(force: bool = False, quiet: bool = True) -> str:
    """Compile the RTL + C API into a shared library. Returns the library path."""
    sources = [os.path.join(HERE, "rtl", "bay_engine.v"),
               os.path.join(HERE, "gen", "lot_a", "bay_map.vh"),
               os.path.join(HERE, "chipsim", "bay_engine_capi.cpp")]
    if not force and os.path.exists(LIB_PATH) and \
            os.path.getmtime(LIB_PATH) > max(os.path.getmtime(s) for s in sources):
        return LIB_PATH
    if not shutil.which("verilator") or not shutil.which("g++"):
        raise ChipUnavailable("verilator and g++ are needed to build the chip library")
    obj = os.path.join(BUILD_DIR, "obj")
    os.makedirs(obj, exist_ok=True)
    run = lambda cmd, **kw: subprocess.run(cmd, check=True, capture_output=quiet, text=True, **kw)
    run(["verilator", "--cc", "--build", "-O3", "--x-assign", "fast", "--x-initial", "fast",
         "--no-timing", "-Wno-WIDTHEXPAND", "-Wno-WIDTHTRUNC", "-CFLAGS", "-fPIC -O2",
         "-I" + os.path.join(HERE, "gen", "lot_a"), "--top-module", "bay_engine",
         "-Mdir", obj, os.path.join(HERE, "rtl", "bay_engine.v")])
    vroot = run(["verilator", "--getenv", "VERILATOR_ROOT"]).stdout.strip() if quiet else \
        subprocess.run(["verilator", "--getenv", "VERILATOR_ROOT"], capture_output=True,
                       text=True, check=True).stdout.strip()
    inc = os.path.join(vroot, "include")
    support = [os.path.join(inc, f) for f in ("verilated.cpp", "verilated_threads.cpp")]
    support = [s for s in support if os.path.exists(s)]
    run(["g++", "-shared", "-fPIC", "-O2", "-std=c++17", "-I", obj, "-I", inc,
         "-I", os.path.join(inc, "vltstd"), os.path.join(HERE, "chipsim", "bay_engine_capi.cpp"),
         os.path.join(obj, "Vbay_engine__ALL.a"), *support, "-o", LIB_PATH, "-lpthread", "-latomic"])
    return LIB_PATH


def _load(auto_build: bool = True) -> ctypes.CDLL:
    path = LIB_PATH
    if not os.path.exists(path):
        if not auto_build:
            raise ChipUnavailable(f"{path} not built; run python -m silicon.chip_engine --build")
        path = build_library()
    lib = ctypes.CDLL(path)
    lib.chip_new.restype = ctypes.c_void_p
    lib.chip_free.argtypes = [ctypes.c_void_p]
    lib.chip_reset.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.chip_frame.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    lib.chip_frame.restype = ctypes.c_int
    lib.chip_bist.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    lib.chip_bist.restype = ctypes.c_int
    lib.chip_cycles.argtypes = [ctypes.c_void_p]
    lib.chip_cycles.restype = ctypes.c_uint64
    return lib


class ChipBayDetector:
    """Drop-in replacement for ParkingSlotDetector that counts bays on the chip."""

    engine = "chip"

    def __init__(self, slots_file: str, auto_build: bool = True, self_test: bool = True):
        from detection.parking_slot_detector import ParkingSlotDetector
        from silicon.model import load_geometry

        self.isp = ParkingSlotDetector(slots_file)          # pre-processing + drawing
        self.geometry = load_geometry(slots_file)
        hdr = open(os.path.join(HERE, "gen", "lot_a", "bay_map.vh")).read()
        if f"NUM_BAYS  = {self.geometry.num_bays};" not in hdr:
            raise ChipUnavailable("chip was generated for a different lot; run silicon/gen_bay_map.py")
        self.positions = self.isp.positions
        self.width, self.height = self.isp.width, self.isp.height
        self.threshold = self.isp.threshold
        self.n_bays = self.geometry.num_bays
        self.n_pixels = self.geometry.width * self.geometry.height
        self._lib = _load(auto_build)
        self._h = self._lib.chip_new()
        self._lib.chip_reset(self._h, int(self.threshold))
        self._occ = np.zeros(self.n_bays, dtype=np.uint8)
        self.self_test_signature: Optional[int] = None
        if self_test:
            sig = ctypes.c_uint32(0)
            ok = self._lib.chip_bist(self._h, ctypes.byref(sig))
            self.self_test_signature = sig.value
            if ok != 1:
                raise ChipUnavailable(f"chip self-test failed (signature {sig.value:08X})")
        self.frames = 0
        self.seconds = 0.0

    @property
    def slot_count(self) -> int:
        return self.n_bays

    def preprocess(self, frame):
        return self.isp.preprocess(frame)

    def process_mask(self, mask: np.ndarray) -> Dict:
        if mask.shape != (self.geometry.height, self.geometry.width):
            raise ValueError(f"frame must be {self.geometry.width}x{self.geometry.height}")
        bits = np.ascontiguousarray((mask != 0).astype(np.uint8).ravel())
        t0 = time.perf_counter()
        free = self._lib.chip_frame(self._h, bits.ctypes.data, self.n_pixels,
                                    self._occ.ctypes.data, self.n_bays)
        self.seconds += time.perf_counter() - t0
        self.frames += 1
        if free < 0:
            raise RuntimeError("chip did not finish the frame")
        statuses = ["filled" if o else "empty" for o in self._occ]
        return {"statuses": statuses, "free": int(free), "total": self.n_bays, "counts": [],
                "engine": "chip"}

    def check_spaces(self, frame) -> Dict:
        return self.process_mask(self.preprocess(frame))

    def draw_overlay(self, frame, result):
        return self.isp.draw_overlay(frame, result)

    def stats(self) -> Dict:
        cyc = int(self._lib.chip_cycles(self._h))
        return {"engine": "chip", "frames": self.frames, "chip_clock_cycles": cyc,
                "self_test_signature": f"{self.self_test_signature:08X}" if self.self_test_signature is not None else None,
                "sim_seconds_per_frame": round(self.seconds / max(1, self.frames), 3)}

    def __del__(self):
        try:
            self._lib.chip_free(self._h)
        except Exception:
            pass


def make_bay_detector(slots_file: str, engine: Optional[str] = None, log=print):
    """Pick the bay engine: 'chip' (Verilog), 'python', or 'auto' (chip if it can be built)."""
    from detection.parking_slot_detector import ParkingSlotDetector
    engine = (engine or os.getenv("PARKVISION_BAY_ENGINE") or "auto").lower()
    if engine in ("chip", "auto"):
        try:
            det = ChipBayDetector(slots_file)
            log(f"bay engine: chip (Verilog bay_engine, self-test signature {det.self_test_signature:08X})")
            return det
        except (ChipUnavailable, OSError, subprocess.CalledProcessError) as e:
            if engine == "chip":
                raise
            log(f"bay engine: python (chip unavailable: {e})")
    det = ParkingSlotDetector(slots_file)
    det.engine = "python"
    return det


if __name__ == "__main__":
    if "--build" in sys.argv:
        print("built", build_library(force="--force" in sys.argv, quiet=False))
