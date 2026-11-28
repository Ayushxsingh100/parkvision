import numpy as np
import cv2

class Heatmap:
    def __init__(self, shape, decay=0.99):
        self.heatmap = np.zeros(shape[:2], dtype=np.float32)
        self.decay = decay

    def update(self, centroids):
        # Apply decay
        self.heatmap *= self.decay
        # Add new positions
        for (x, y) in centroids:
            if 0 <= x < self.heatmap.shape[1] and 0 <= y < self.heatmap.shape[0]:
                self.heatmap[y, x] += 1

    def get_overlay(self, frame):
        # Normalize and apply colormap
        norm = cv2.normalize(self.heatmap, None, 0, 255, cv2.NORM_MINMAX, dtype=cv2.CV_8U)
        colored = cv2.applyColorMap(norm, cv2.COLORMAP_JET)
        overlay = cv2.addWeighted(frame, 0.6, colored, 0.4, 0)
        return overlay