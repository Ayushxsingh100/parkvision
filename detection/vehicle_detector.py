"""YOLOv8 vehicle detector (COCO classes car, motorcycle, bus, truck)."""

from __future__ import annotations

from typing import List, Tuple

VEHICLE_CLASSES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}

Detection = Tuple[List[int], float, int]   # ([x1, y1, x2, y2], confidence, class_id)


class VehicleDetector:
    def __init__(self, model_path: str, conf: float = 0.35, imgsz: int = 640):
        from ultralytics import YOLO
        self.model = YOLO(model_path)
        self.conf = conf
        self.imgsz = imgsz

    def detect(self, frame) -> List[Detection]:
        results = self.model(frame, conf=self.conf, imgsz=self.imgsz, verbose=False,
                             classes=list(VEHICLE_CLASSES))[0]
        detections: List[Detection] = []
        for box in results.boxes:
            x1, y1, x2, y2 = map(int, box.xyxy[0])
            detections.append(([x1, y1, x2, y2], float(box.conf[0]), int(box.cls[0])))
        return detections
