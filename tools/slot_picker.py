"""
Draw or fix bay rectangles on a reference frame of the lot camera.

    python tools/slot_picker.py [image] [config/parking_slots.json]

Left-click   add a bay with its top-left corner at the mouse position
Right-click  remove the bay under the mouse
s            save          q   quit without saving

Bay size comes from the JSON file (slot_width x slot_height).
"""

import json
import os
import sys

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
image_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "carParkImg.png")
cfg_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "config", "parking_slots.json")

cfg = json.load(open(cfg_path)) if os.path.exists(cfg_path) else {"slot_width": 104, "slot_height": 44, "positions": []}
W, H = cfg["slot_width"], cfg["slot_height"]
positions = [list(p) for p in cfg["positions"]]


def on_mouse(event, x, y, *_):
    if event == cv2.EVENT_LBUTTONDOWN:
        positions.append([x, y])
    elif event == cv2.EVENT_RBUTTONDOWN:
        for i, (px, py) in enumerate(positions):
            if px <= x <= px + W and py <= y <= py + H:
                positions.pop(i)
                break


cv2.namedWindow("slots")
cv2.setMouseCallback("slots", on_mouse)
while True:
    img = cv2.imread(image_path)
    for i, (x, y) in enumerate(positions):
        cv2.rectangle(img, (x, y), (x + W, y + H), (0, 200, 255), 2)
        cv2.putText(img, str(i + 1), (x + 4, y + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2)
    cv2.imshow("slots", img)
    key = cv2.waitKey(30) & 0xFF
    if key == ord("s"):
        cfg["positions"] = positions
        cfg["image_size"] = [img.shape[1], img.shape[0]]
        json.dump(cfg, open(cfg_path, "w"), indent=1)
        print(f"Saved {len(positions)} bays to {cfg_path}")
    elif key == ord("q"):
        break
cv2.destroyAllWindows()
