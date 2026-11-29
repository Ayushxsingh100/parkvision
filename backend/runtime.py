"""
Camera runtime: feeds bay states and traffic events into the app.

Two interchangeable sources:

* DemoReplay  - replays demo_data/timeline.json (produced offline by
                tools/precompute_demo.py) in a loop, in step with the annotated
                demo videos that the browser plays. No OpenCV or PyTorch needed.
* LiveCameras - runs the real pipeline (backend/vision.py) on each camera source
                in background threads and serves an MJPEG stream per camera.

Both publish through the same functions, so the rest of the app does not care
which one is running.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, List, Optional

from backend import storage, timeutil
from backend.config import Config
from backend.extensions import socketio
from soft_computing.violation_evaluator import FuzzyViolationEvaluator

_state_lock = threading.Lock()
camera_state: Dict[str, Dict[str, Any]] = {}     # cam_id -> latest stats
recent_events: List[Dict[str, Any]] = []         # newest first, capped
_evaluator: Optional[FuzzyViolationEvaluator] = None


def _publish_slots(cam_id: str, statuses: List[str]) -> None:
    storage.set_physical_statuses(cam_id, statuses)
    summary = storage.occupancy_summary()
    socketio.emit("slots", {"camera": cam_id, "statuses": statuses, "summary": summary})


def _publish_stats(cam_id: str, stats: Dict[str, Any]) -> None:
    with _state_lock:
        camera_state.setdefault(cam_id, {}).update(stats, updated=time.time())
    socketio.emit("stats", {"camera": cam_id, **stats})


def _publish_speed_event(cam_id: str, ev: Dict[str, Any]) -> None:
    record = {
        "camera_id": cam_id, "speed": ev["speed"], "plate": ev.get("plate"),
        "severity": ev["severity"], "fine": ev["fine"], "message": ev["message"],
        "timestamp": timeutil.now_iso(),
    }
    storage.add_vehicle(plate=ev.get("plate"), speed=ev["speed"], camera_id=cam_id,
                        violation=ev["speed"] > Config.SPEED_LIMIT_KMPH)
    if ev.get("certified"):
        v = storage.add_violation(kind="speeding", camera_id=cam_id, fine_amount=ev["fine"],
                                  plate=ev.get("plate"), speed=ev["speed"], severity=ev["severity"],
                                  confidence=ev.get("confidence"), message=ev["message"])
        record["violation_id"] = v["id"]
        record["timestamp"] = v["timestamp"]
    with _state_lock:
        recent_events.insert(0, record)
        del recent_events[50:]
    socketio.emit("speed", record)


# --------------------------------------------------------------------- demo


def _clean_footage(cam: Dict[str, Any]) -> Dict[str, str]:
    """The same clip without drawn-on annotations, if it was exported (static/demo/<id>-clean.mp4).
    The website draws its own live bay overlay on top of it."""
    video = cam.get("video", "")
    clean = video.replace(".mp4", "-clean.mp4")
    path = os.path.join(Config.DEMO_VIDEO_DIR, os.path.basename(clean))
    if video and os.path.exists(path):
        return {"clean_video": clean, "clean_poster": clean.replace(".mp4", ".jpg")}
    return {}

class DemoReplay:
    """Loops the pre-computed timeline. Position = (now - origin) mod duration."""

    def __init__(self, timeline_path: str = Config.DEMO_TIMELINE):
        if not os.path.exists(timeline_path):
            raise FileNotFoundError(
                f"{timeline_path} is missing. Run `python tools/precompute_demo.py` first.")
        with open(timeline_path, encoding="utf-8") as f:
            self.timeline = json.load(f)
        self.cameras: Dict[str, Dict[str, Any]] = self.timeline["cameras"]
        self.origin = time.time()
        self._thread: Optional[threading.Thread] = None
        # Re-score demo speed events with the live fuzzy evaluator so the fine and
        # severity always reflect the current rules.
        global _evaluator
        _evaluator = FuzzyViolationEvaluator(speed_limit_kmph=Config.SPEED_LIMIT_KMPH)

    def position(self, cam_id: str) -> float:
        dur = self.cameras[cam_id]["duration"]
        return (time.time() - self.origin) % dur

    def camera_list(self) -> List[Dict[str, Any]]:
        out = []
        for cid, c in self.cameras.items():
            out.append({"id": cid, "name": c["name"], "type": c["type"],
                        "description": c.get("description", ""), "mode": "demo",
                        "video": c["video"], "poster": c["poster"],
                        "duration": c["duration"], "position": round(self.position(cid), 3),
                        **_clean_footage(c),
                        **({"bay_engine": c["bay_engine"]} if c.get("bay_engine") else {})})
        return out

    def slot_layout(self, cam_id: str) -> List[Any]:
        from backend.config import ROOT_DIR
        with open(os.path.join(ROOT_DIR, "config", "parking_slots.json"), encoding="utf-8") as f:
            return json.load(f)["positions"]

    def start(self) -> None:
        for cid, c in self.cameras.items():
            if c["type"] == "lot":
                storage.ensure_parking_slots(cid, self.slot_layout(cid))
                state = c["slot_states"][0]["s"] if c["slot_states"] else ""
                storage.set_physical_statuses(cid, ["filled" if ch == "1" else "empty" for ch in state])
        self._seed_recent_events()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="demo-replay")
        self._thread.start()

    def _seed_recent_events(self) -> None:
        """Show the readings from the previous loop of the clip, so the page is not empty at start."""
        from datetime import timedelta
        now = timeutil.now()
        seeded = []
        for cid, cam in self.cameras.items():
            pos = self.position(cid)
            for ev in cam.get("events", []):
                ago = (pos - ev["t"]) % cam["duration"]
                verdict = _evaluator.evaluate_violation(ev["speed"], 0.9, 0.9)
                seeded.append((ago, {"camera_id": cid, "speed": ev["speed"], "plate": None,
                                     "severity": verdict["severity_label"], "fine": verdict["fine_amount"],
                                     "message": verdict["advisory_message"],
                                     "timestamp": (now - timedelta(seconds=ago)).isoformat(timespec="seconds")}))
        with _state_lock:
            recent_events[:] = [e for _, e in sorted(seeded, key=lambda p: p[0])]

    def _state_at(self, cam: Dict[str, Any], pos: float) -> str:
        current = cam["slot_states"][0]["s"]
        for entry in cam["slot_states"]:
            if entry["t"] <= pos:
                current = entry["s"]
            else:
                break
        return current

    def _sample_at(self, cam: Dict[str, Any], pos: float) -> Dict[str, Any]:
        best = cam["samples"][0] if cam["samples"] else {}
        for s in cam["samples"]:
            if s["t"] <= pos:
                best = s
            else:
                break
        return {k: v for k, v in best.items() if k != "t"}

    def _loop(self) -> None:
        last_pos: Dict[str, float] = {}
        last_state: Dict[str, str] = {}
        last_stats_emit = 0.0
        while True:
            for cid, cam in self.cameras.items():
                pos = self.position(cid)
                prev = last_pos.get(cid, pos)
                wrapped = pos < prev
                if cam["type"] == "lot":
                    state = self._state_at(cam, pos)
                    if state != last_state.get(cid):
                        last_state[cid] = state
                        _publish_slots(cid, ["filled" if ch == "1" else "empty" for ch in state])
                else:
                    for ev in cam.get("events", []):
                        crossed = (prev < ev["t"] <= pos) or (wrapped and (ev["t"] > prev or ev["t"] <= pos))
                        if crossed:
                            verdict = _evaluator.evaluate_violation(ev["speed"], 0.9, 0.9)
                            _publish_speed_event(cid, {
                                **ev, "severity": verdict["severity_label"],
                                "fine": verdict["fine_amount"],
                                "certified": verdict["is_certified_citation"],
                                "confidence": verdict["evidentiary_confidence"],
                                "message": verdict["advisory_message"],
                            })
                last_pos[cid] = pos
            if time.time() - last_stats_emit > 1.0:
                last_stats_emit = time.time()
                for cid, cam in self.cameras.items():
                    _publish_stats(cid, self._sample_at(cam, self.position(cid)))
            socketio.sleep(0.2)


# --------------------------------------------------------------------- live

class LiveCameras:
    """Runs YOLOv8 + DeepSORT (+ EasyOCR) and pixel counting on real sources."""

    def __init__(self):
        with open(Config.CAMERAS_JSON, encoding="utf-8") as f:
            self.cams = json.load(f)["cameras"]
        self.frames: Dict[str, bytes] = {}
        self.frame_lock = threading.Lock()
        self.engines: Dict[str, Dict[str, Any]] = {}

    def camera_list(self) -> List[Dict[str, Any]]:
        return [{"id": c["id"], "name": c["name"], "type": c["type"],
                 "description": c.get("description", ""), "mode": "live",
                 "stream": f"/api/cameras/{c['id']}/stream",
                 **({"bay_engine": self.engines[c["id"]]} if c["id"] in self.engines else {})}
                for c in self.cams]

    def start(self) -> None:
        for cam in self.cams:
            if cam["type"] == "lot":
                from detection.parking_slot_detector import load_slot_config
                from backend.vision import resolve
                cfg = load_slot_config(resolve(cam.get("slots_file", "config/parking_slots.json")))
                storage.ensure_parking_slots(cam["id"], cfg["positions"])
            threading.Thread(target=self._run, args=(cam,), daemon=True, name=f"cam-{cam['id']}").start()

    def latest_jpeg(self, cam_id: str) -> Optional[bytes]:
        with self.frame_lock:
            return self.frames.get(cam_id)

    def _run(self, cam: Dict[str, Any]) -> None:
        import cv2
        from backend.vision import LaneProcessor, LotProcessor, resolve

        src = cam["source"]
        is_file = not str(src).startswith(("rtsp://", "http://", "https://")) and not str(src).isdigit()
        source = resolve(src) if is_file else (int(src) if str(src).isdigit() else src)
        cap = cv2.VideoCapture(source)
        if not cap.isOpened():
            storage.add_log(camera_id=cam["id"], level="error", message=f"Cannot open source {src}")
            return
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        plates = None
        if cam["type"] == "lane" and cam.get("read_plates"):
            from detection.plate_detector import PlateDetector
            plates = PlateDetector(Config.PLATE_MODEL_PATH, cam.get("ocr_ignore_regions", []))
        proc = LaneProcessor(cam, size, plate_detector=plates) if cam["type"] == "lane" else LotProcessor(cam)
        if cam["type"] == "lot":
            self.engines[cam["id"]] = {"engine": proc.engine, "live": True}
            storage.add_log(camera_id=cam["id"], level="info", message=f"Bay engine: {proc.engine}")
        storage.add_log(camera_id=cam["id"], level="info", message=f"Camera started ({src})")

        idx, loop_offset, last_state, last_stats = 0, 0.0, None, 0.0
        occupied_since: Dict[int, float] = {}
        while True:
            ok, frame = cap.read()
            if not ok:
                if is_file:                     # loop video files
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    loop_offset += idx / fps
                    idx = 0
                    continue
                time.sleep(0.5)
                continue
            t = loop_offset + idx / fps       # video time, not wall-clock time
            idx += 1
            res = proc.process(frame, t)
            ok_enc, buf = cv2.imencode(".jpg", res.annotated, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ok_enc:
                with self.frame_lock:
                    self.frames[cam["id"]] = buf.tobytes()
            for ev in res.events:
                _publish_speed_event(cam["id"], ev)
            if res.slot_statuses is not None:
                if res.slot_statuses != last_state:
                    last_state = list(res.slot_statuses)
                    _publish_slots(cam["id"], last_state)
                if cam.get("overstay_rule"):
                    self._check_overstay(cam["id"], res.slot_statuses, occupied_since)
            if time.time() - last_stats > 1.0:
                last_stats = time.time()
                _publish_stats(cam["id"], res.stats)
            if is_file:
                time.sleep(max(0.0, 1.0 / fps - 0.001))

    @staticmethod
    def _check_overstay(cam_id: str, statuses: List[str], since: Dict[int, float]) -> None:
        """Real cameras only: flag a bay occupied longer than OVERSTAY_MINUTES, once per stay."""
        now = time.time()
        limit = Config.OVERSTAY_MINUTES * 60
        for i, s in enumerate(statuses):
            if s != "filled":
                since.pop(i, None)
                continue
            start = since.setdefault(i, now)
            if start > 0 and now - start > limit:
                storage.add_violation(kind="overstay", camera_id=cam_id, fine_amount=200.0, slot_index=i,
                                      message=f"Bay {i + 1} occupied for over {Config.OVERSTAY_MINUTES:.0f} min")
                since[i] = -1.0   # flagged; reset only when the car leaves


runtime: Optional[Any] = None


def start_runtime():
    global runtime
    if runtime is not None:
        return runtime
    runtime = LiveCameras() if Config.MODE == "live" else DemoReplay()
    runtime.start()
    return runtime
