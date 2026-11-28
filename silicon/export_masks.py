"""
Export the camera's edge maps for hardware simulation, plus the software answers.

    python silicon/export_masks.py [num_frames]

Writes (to silicon/build/):
  masks.bin       every frame's binary edge map, 1 bit per pixel, packed row-major
  software.json   what detection/parking_slot_detector.py decides for each frame
Needs OpenCV (requirements-live.txt).
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from detection.parking_slot_detector import ParkingSlotDetector  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "silicon", "build")


def main(limit=None):
    os.makedirs(BUILD, exist_ok=True)
    det = ParkingSlotDetector(os.path.join(ROOT, "config", "parking_slots.json"))
    cap = cv2.VideoCapture(os.path.join(ROOT, "videos", "parking_lot.mp4"))
    frames = []
    with open(os.path.join(BUILD, "masks.bin"), "wb") as out:
        while limit is None or len(frames) < limit:
            ok, frame = cap.read()
            if not ok:
                break
            mask = det.preprocess(frame)                     # the edge map the counter sees
            out.write(np.packbits((mask != 0).astype(np.uint8), axis=None).tobytes())
            res = det.check_spaces(frame)                    # the software's decision
            frames.append({
                "free": res["free"],
                "occupied": "".join("1" if s == "filled" else "0" for s in res["statuses"]),
                "counts": res["counts"],
            })
    with open(os.path.join(BUILD, "software.json"), "w") as f:
        json.dump({"width": int(mask.shape[1]), "height": int(mask.shape[0]),
                   "threshold": det.threshold, "frames": frames}, f)
    print(f"exported {len(frames)} frames to {os.path.relpath(BUILD)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
