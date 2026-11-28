"""
Run the full computer-vision pipeline once, offline, and save the results for demo mode.

Outputs
-------
static/demo/<camera>.mp4      annotated video (H.264, plays in every browser)
static/demo/<camera>.jpg      poster frame
demo_data/timeline.json       what the pipeline saw over time:
                              bay states for the lot camera, speed events and
                              vehicle counts for the lane camera

The demo server replays this timeline in a loop, in sync with the videos, so the
website behaves like the live system without needing a GPU or 1.5 GB of RAM.

Usage:  python tools/precompute_demo.py            (needs requirements-live.txt)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2  # noqa: E402

from backend.config import ROOT_DIR, Config  # noqa: E402
from backend.vision import LaneProcessor, LotProcessor, resolve  # noqa: E402

OUT_VIDEO_DIR = Config.DEMO_VIDEO_DIR
MAX_WIDTH = 960


def open_writer(path: str, width: int, height: int, fps: float) -> subprocess.Popen:
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", f"{fps:.3f}",
        "-i", "-",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", "-an", path,
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def process_camera(cam: dict) -> dict:
    src = resolve(cam["source"])
    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        raise SystemExit(f"Cannot open {src}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    scale = min(1.0, MAX_WIDTH / w)
    ow, oh = int(w * scale) // 2 * 2, int(h * scale) // 2 * 2

    processor = LaneProcessor(cam, (w, h)) if cam["type"] == "lane" else LotProcessor(cam)
    video_path = os.path.join(OUT_VIDEO_DIR, f"{cam['id']}.mp4")
    writer = open_writer(video_path, ow, oh, fps)

    samples, events, slot_states = [], [], []
    last_state = None
    started = time.time()
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = idx / fps
        res = processor.process(frame, t)
        out = cv2.resize(res.annotated, (ow, oh), interpolation=cv2.INTER_AREA) if scale < 1 else res.annotated
        writer.stdin.write(out.tobytes())
        if idx == int(fps * 1.5):
            cv2.imwrite(os.path.join(OUT_VIDEO_DIR, f"{cam['id']}.jpg"), out,
                        [cv2.IMWRITE_JPEG_QUALITY, 80])

        if idx % max(1, int(fps / 2)) == 0:
            samples.append({"t": round(t, 2), **res.stats})
        for ev in res.events:
            events.append({"t": round(t, 2), **ev})
        if res.slot_statuses is not None:
            state = "".join("1" if s == "filled" else "0" for s in res.slot_statuses)
            if state != last_state:
                slot_states.append({"t": round(t, 2), "s": state})
                last_state = state
        idx += 1
        if idx % 100 == 0:
            print(f"  {cam['id']}: {idx}/{n} frames ({time.time() - started:.0f}s)")

    writer.stdin.close()
    writer.wait()
    cap.release()
    duration = idx / fps
    print(f"  {cam['id']}: done, {idx} frames, {duration:.1f}s of video, "
          f"{len(events)} speed events, {len(slot_states)} bay-state changes")
    info = {
        "id": cam["id"], "name": cam["name"], "type": cam["type"],
        "description": cam.get("description", ""),
        "duration": round(duration, 3), "fps": round(fps, 3), "frame_size": [w, h],
        "video": f"/static/demo/{cam['id']}.mp4", "poster": f"/static/demo/{cam['id']}.jpg",
        "samples": samples,
    }
    if cam["type"] == "lane":
        info["events"] = events
        info["speed_limit_kmph"] = Config.SPEED_LIMIT_KMPH
    else:
        info["slot_states"] = slot_states
    return info


def main() -> None:
    os.makedirs(OUT_VIDEO_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(Config.DEMO_TIMELINE), exist_ok=True)
    with open(Config.CAMERAS_JSON, encoding="utf-8") as f:
        cams = json.load(f)["cameras"]
    timeline = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "cameras": {}}
    for cam in cams:
        print(f"Processing {cam['id']} ({cam['name']}) ...")
        timeline["cameras"][cam["id"]] = process_camera(cam)
    with open(Config.DEMO_TIMELINE, "w", encoding="utf-8") as f:
        json.dump(timeline, f, separators=(",", ":"))
    print(f"Wrote {os.path.relpath(Config.DEMO_TIMELINE, ROOT_DIR)}")


if __name__ == "__main__":
    main()
