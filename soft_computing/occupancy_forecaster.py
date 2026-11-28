"""
24-hour occupancy forecast with a small LSTM network.

Model
-----
Input: the last ``WINDOW`` hours, each described by 7 features
    sin/cos of hour, sin/cos of weekday, weekend flag, occupancy (0-1),
    change in occupancy since the previous hour.
Network: 2-layer LSTM (hidden size 32) -> Linear(32,16) -> ReLU -> Linear(16,1) -> sigmoid
Output: occupancy share for the next hour.

The 24-hour forecast is produced autoregressively: each prediction is appended to
the window and fed back in to predict the following hour.

Training happens offline in ``tools/train_forecaster.py`` (PyTorch). That script
exports the weights to ``forecaster_weights.npz``; this module re-implements the
LSTM forward pass in NumPy, so the web server does not need PyTorch.

Honest limitation: the lot has no historical data yet, so the network is trained on
synthetic weekly demand profiles with noise (see the training script). With real
logged occupancy the same pipeline can be retrained.
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
WEIGHTS_PATH = os.path.join(HERE, "forecaster_weights.npz")
METRICS_PATH = os.path.join(HERE, "forecaster_metrics.json")
WINDOW = 6

# Typical hourly occupancy (%) used to generate training data and to seed the window.
WEEKDAY_PROFILE = np.array([
    14, 11, 9, 8, 10, 18, 35, 68, 88, 92, 84, 76,
    71, 65, 68, 77, 85, 91, 89, 78, 62, 45, 29, 19], dtype=float)
WEEKEND_PROFILE = np.array([
    22, 16, 12, 10, 9, 12, 18, 28, 42, 58, 72, 81,
    86, 88, 85, 82, 80, 76, 68, 55, 42, 33, 27, 24], dtype=float)


def profile_for(dt: datetime) -> float:
    prof = WEEKEND_PROFILE if dt.weekday() >= 5 else WEEKDAY_PROFILE
    return float(prof[dt.hour])


def features(dt: datetime, occ: float, prev_occ: float) -> List[float]:
    h, d = dt.hour, dt.weekday()
    return [
        math.sin(2 * math.pi * h / 24), math.cos(2 * math.pi * h / 24),
        math.sin(2 * math.pi * d / 7), math.cos(2 * math.pi * d / 7),
        1.0 if d >= 5 else 0.0, occ, occ - prev_occ,
    ]


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


class NumpyLSTM:
    """Forward pass identical to torch.nn.LSTM (gate order i, f, g, o) + the head."""

    def __init__(self, weights: Dict[str, np.ndarray]):
        self.w = weights
        self.layers = int(weights["num_layers"])
        self.hidden = int(weights["hidden_size"])

    def predict(self, seq: np.ndarray) -> float:
        x = seq
        for layer in range(self.layers):
            w_ih, w_hh = self.w[f"lstm.weight_ih_l{layer}"], self.w[f"lstm.weight_hh_l{layer}"]
            b = self.w[f"lstm.bias_ih_l{layer}"] + self.w[f"lstm.bias_hh_l{layer}"]
            h = np.zeros(self.hidden)
            c = np.zeros(self.hidden)
            outs = []
            for t in range(x.shape[0]):
                gates = w_ih @ x[t] + w_hh @ h + b
                i, f, g, o = np.split(gates, 4)
                c = _sigmoid(f) * c + _sigmoid(i) * np.tanh(g)
                h = _sigmoid(o) * np.tanh(c)
                outs.append(h)
            x = np.stack(outs)
        z = np.maximum(0.0, self.w["fc.0.weight"] @ x[-1] + self.w["fc.0.bias"])
        z = self.w["fc.2.weight"] @ z + self.w["fc.2.bias"]
        return float(_sigmoid(z)[0])


class OccupancyForecastingEngine:
    def __init__(self, weights_path: str = WEIGHTS_PATH):
        self.model: Optional[NumpyLSTM] = None
        if os.path.exists(weights_path):
            with np.load(weights_path) as data:
                self.model = NumpyLSTM({k: data[k] for k in data.files})
        self.metrics: Dict[str, Any] = {}
        if os.path.exists(METRICS_PATH):
            with open(METRICS_PATH, encoding="utf-8") as f:
                self.metrics = json.load(f)

    def _predict_next(self, window: List[List[float]]) -> float:
        if self.model is None:          # graceful fallback: seasonal profile
            return float("nan")
        return self.model.predict(np.asarray(window, dtype=float))

    def forecast_24h(self, current_occupancy_pct: float, start_dt: datetime) -> Dict[str, Any]:
        """Forecast the next 24 hours starting from the current (camera-measured) occupancy."""
        now = start_dt.replace(minute=0, second=0, microsecond=0)
        current = float(np.clip(current_occupancy_pct, 0, 100)) / 100.0

        # Seed the window with the typical profile for the past hours, ending at "now".
        history = []
        for k in range(WINDOW - 1, 0, -1):
            history.append((now - timedelta(hours=k), profile_for(now - timedelta(hours=k)) / 100.0))
        history.append((now, current))
        occs = [o for _, o in history]
        window = [features(dt, o, occs[i - 1] if i else o) for i, (dt, o) in enumerate(history)]

        projections = []
        prev = current
        for step in range(1, 25):
            target = now + timedelta(hours=step)
            pred = self._predict_next(window[-WINDOW:])
            if math.isnan(pred):
                pred = profile_for(target) / 100.0
            pct = round(float(np.clip(pred, 0.0, 1.0)) * 100.0, 1)
            projections.append({
                "hour_label": target.strftime("%H:00"),
                "iso": target.isoformat(),
                "occupancy_pct": pct,
                "level": _level(pct),
            })
            window.append(features(target, pred, prev))
            prev = pred

        peak = max(projections, key=lambda p: p["occupancy_pct"])
        quiet = min(projections[:12], key=lambda p: p["occupancy_pct"])
        if peak["occupancy_pct"] >= 80:
            advice = (f"Busiest around {peak['hour_label']} (about {peak['occupancy_pct']:.0f}% full). "
                      f"Book ahead or arrive before then.")
        else:
            advice = (f"No crunch expected. Peak is about {peak['occupancy_pct']:.0f}% at "
                      f"{peak['hour_label']}.")
        return {
            "current_occupancy_pct": round(current * 100, 1),
            "generated_at": start_dt.isoformat(timespec="seconds"),
            "peak_hour": peak["hour_label"],
            "peak_occupancy_pct": peak["occupancy_pct"],
            "quietest_hour_next_12h": quiet["hour_label"],
            "advice": advice,
            "model": "LSTM (numpy inference)" if self.model else "seasonal profile (model weights missing)",
            "model_metrics": self.metrics,
            "hourly_projections": projections,
        }


def _level(pct: float) -> str:
    if pct >= 85:
        return "full"
    if pct >= 70:
        return "busy"
    if pct >= 40:
        return "moderate"
    return "quiet"
