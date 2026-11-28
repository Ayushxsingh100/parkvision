"""DeepSORT multi-object tracker wrapper (keeps a stable ID per vehicle)."""

from __future__ import annotations


class Tracker:
    def __init__(self, max_age: int = 30, n_init: int = 2):
        from deep_sort_realtime.deepsort_tracker import DeepSort
        self.tracker = DeepSort(max_age=max_age, n_init=n_init)

    def update(self, detections, frame):
        """detections: list of ([left, top, width, height], confidence, class_id)."""
        return self.tracker.update_tracks(detections, frame=frame)
