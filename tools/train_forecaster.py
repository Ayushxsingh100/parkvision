"""
Train the occupancy LSTM and export it for NumPy inference.

Data: 16 weeks of synthetic hourly occupancy built from weekday / weekend demand
profiles, plus day-to-day variation (some days busier than others), hourly noise
and occasional event spikes. Weeks 1-12 train, weeks 13-16 are held out.

The script prints the held-out mean absolute error of the LSTM next to two simple
baselines, so you can see whether the network actually learns something:
  * persistence  - "next hour = this hour"
  * seasonal     - "next hour = the typical profile value for that hour"

Usage: python tools/train_forecaster.py      (needs PyTorch, see requirements-live.txt)
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import torch  # noqa: E402
import torch.nn as nn  # noqa: E402

from soft_computing.occupancy_forecaster import (  # noqa: E402
    METRICS_PATH, WEIGHTS_PATH, WINDOW, NumpyLSTM, features, profile_for,
)

SEED = 7
WEEKS, TRAIN_WEEKS = 16, 12


class LSTMForecaster(nn.Module):
    def __init__(self, input_dim=7, hidden=32, layers=2):
        super().__init__()
        self.lstm = nn.LSTM(input_dim, hidden, num_layers=layers, batch_first=True, dropout=0.1)
        self.fc = nn.Sequential(nn.Linear(hidden, 16), nn.ReLU(), nn.Linear(16, 1), nn.Sigmoid())

    def forward(self, x):
        out, _ = self.lstm(x)
        return self.fc(out[:, -1, :])


def synthetic_series(rng: np.random.Generator):
    start = datetime(2026, 1, 5)          # a Monday
    hours = WEEKS * 7 * 24
    times = [start + timedelta(hours=h) for h in range(hours)]
    occ = np.zeros(hours)
    day_factor = 1.0
    for i, t in enumerate(times):
        if t.hour == 0:
            day_factor = rng.normal(1.0, 0.08)                 # busier / quieter days
        base = profile_for(t) * day_factor
        occ[i] = base + rng.normal(0, 4)
    for _ in range(WEEKS * 2):                                  # events: 3-5 hour spikes
        s = rng.integers(0, hours - 6)
        occ[s:s + rng.integers(3, 6)] += rng.uniform(8, 18)
    occ = np.clip(occ, 2, 99) / 100.0
    # light smoothing: occupancy cannot jump arbitrarily within an hour
    occ = np.convolve(occ, [0.25, 0.5, 0.25], mode="same")
    return times, occ


def make_windows(times, occ):
    feats = [features(t, occ[i], occ[i - 1] if i else occ[i]) for i, t in enumerate(times)]
    X, y = [], []
    for i in range(WINDOW - 1, len(occ) - 1):
        X.append(feats[i - WINDOW + 1:i + 1])
        y.append(occ[i + 1])
    return np.array(X, dtype=np.float32), np.array(y, dtype=np.float32)


def main():
    rng = np.random.default_rng(SEED)
    torch.manual_seed(SEED)
    times, occ = synthetic_series(rng)
    X, y = make_windows(times, occ)
    split = TRAIN_WEEKS * 7 * 24 - WINDOW
    Xtr, ytr, Xte, yte = X[:split], y[:split], X[split:], y[split:]

    model = LSTMForecaster()
    opt = torch.optim.Adam(model.parameters(), lr=3e-3)
    loss_fn = nn.MSELoss()
    Xt, yt = torch.tensor(Xtr), torch.tensor(ytr).unsqueeze(1)
    for epoch in range(60):
        model.train()
        perm = torch.randperm(len(Xt))
        for b in range(0, len(Xt), 128):
            idx = perm[b:b + 128]
            opt.zero_grad()
            loss = loss_fn(model(Xt[idx]), yt[idx])
            loss.backward()
            opt.step()
        if (epoch + 1) % 20 == 0:
            print(f"epoch {epoch + 1}: train mse {loss.item():.5f}")

    model.eval()
    with torch.no_grad():
        pred = model(torch.tensor(Xte)).squeeze(1).numpy()
    mae_lstm = float(np.mean(np.abs(pred - yte)) * 100)
    persistence = Xte[:, -1, 5]
    mae_persist = float(np.mean(np.abs(persistence - yte)) * 100)
    test_times = times[split + WINDOW:split + WINDOW + len(yte)]
    seasonal = np.array([profile_for(t) / 100 for t in test_times])
    mae_seasonal = float(np.mean(np.abs(seasonal - yte)) * 100)

    weights = {k: v.detach().numpy() for k, v in model.state_dict().items()}
    weights["num_layers"] = np.array(2)
    weights["hidden_size"] = np.array(32)
    np.savez_compressed(WEIGHTS_PATH, **weights)

    # Check the NumPy re-implementation matches PyTorch.
    np_model = NumpyLSTM({k: np.asarray(v) for k, v in weights.items()})
    diff = max(abs(np_model.predict(Xte[i]) - float(pred[i])) for i in range(50))

    metrics = {
        "trained_on": "synthetic hourly occupancy, 12 weeks train / 4 weeks test",
        "window_hours": WINDOW,
        "test_mae_pct_points": round(mae_lstm, 2),
        "baseline_persistence_mae": round(mae_persist, 2),
        "baseline_seasonal_mae": round(mae_seasonal, 2),
        "numpy_vs_torch_max_abs_diff": float(f"{diff:.2e}"),
    }
    with open(METRICS_PATH, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
