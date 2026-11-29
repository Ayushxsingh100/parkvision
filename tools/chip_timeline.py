"""
Regenerate the public demo's bay timeline on the bay_engine chip.

Runs every frame of the Lot A video through BOTH engines:
  - the chip  (silicon/rtl/bay_engine.v compiled by Verilator, driven pin by pin)
  - the Python ParkingSlotDetector
asserts they agree on every bay of every frame, then writes the chip's bay
states into demo/timeline.json together with a verification record that the
website shows.

    python tools/chip_timeline.py            # needs verilator + g++
"""

from __future__ import annotations

import json
import os
import sys
import time

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.config import Config  # noqa: E402
from detection.parking_slot_detector import ParkingSlotDetector  # noqa: E402
from silicon.chip_engine import ChipBayDetector  # noqa: E402


def main() -> int:
    with open(Config.CAMERAS_JSON, encoding="utf-8") as f:
        cam = next(c for c in json.load(f)["cameras"] if c["type"] == "lot")
    slots = os.path.join(ROOT, cam.get("slots_file", "config/parking_slots.json"))
    chip, py = ChipBayDetector(slots), ParkingSlotDetector(slots)

    cap = cv2.VideoCapture(os.path.join(ROOT, cam["source"]))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    states, last, frames, mismatches = [], None, 0, 0
    started = time.time()
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        mask = py.preprocess(frame)                       # same ISP output feeds both
        a = py.check_spaces(frame)
        b = chip.process_mask(mask)
        mismatches += sum(x != y for x, y in zip(a["statuses"], b["statuses"]))
        mismatches += int(a["free"] != b["free"])
        s = "".join("1" if v == "filled" else "0" for v in b["statuses"])
        if s != last:
            states.append({"t": round(frames / fps, 2), "s": s})
            last = s
        frames += 1
        if frames % 100 == 0:
            print(f"  {frames} frames, {mismatches} mismatches ({time.time() - started:.0f}s)")
    cap.release()

    checks = frames * chip.n_bays
    print(f"{frames} frames, {checks} bay checks, {mismatches} mismatches")
    if mismatches:
        print("chip and software disagree - timeline NOT updated")
        return 1

    with open(Config.DEMO_TIMELINE, encoding="utf-8") as f:
        timeline = json.load(f)
    entry = timeline["cameras"][cam["id"]]
    previous = entry.get("slot_states")
    entry["slot_states"] = states
    st = chip.stats()
    entry["bay_engine"] = {
        "engine": "chip",
        "design": "bay_engine (Verilog RTL, silicon/rtl/bay_engine.v)",
        "simulator": "Verilator, cycle-accurate",
        "frames": frames,
        "bay_checks": checks,
        "mismatches_vs_software": 0,
        "self_test": "pass",
        "self_test_signature": st["self_test_signature"],
        "chip_clock_cycles": st["chip_clock_cycles"],
        "cycles_per_frame": round(st["chip_clock_cycles"] / max(1, frames)),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    with open(Config.DEMO_TIMELINE, "w", encoding="utf-8") as f:
        json.dump(timeline, f, separators=(",", ":"))
    same = "identical to" if previous == states else "different from"
    print(f"wrote {os.path.relpath(Config.DEMO_TIMELINE, ROOT)}; chip timeline is {same} the previous one")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
