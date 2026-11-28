"""
Tune the fuzzy allocator's membership boundaries with PSO and save them to
backend/config_optimized.json (loaded by the server at start-up).

Usage: python tools/tune_fuzzy.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.config import Config  # noqa: E402
from backend.lot import make_scenarios  # noqa: E402
from soft_computing.pso_tuner import PSOTuner  # noqa: E402

if __name__ == "__main__":
    train = make_scenarios(120, seed=1)
    test = make_scenarios(120, seed=2)
    tuner = PSOTuner(train, num_particles=24, max_iterations=40, seed=0)
    res = tuner.save_optimized_config(Config.OPTIMIZED_CONFIG_PATH,
                                      extra={"ga_weights": {"w1_suitability": 2.0, "w2_distance": 0.7}})
    held_out = PSOTuner(test)
    from soft_computing.fuzzy_allocation import DEFAULT_PARAMS
    metrics = {
        "train_regret_default_s": res["baseline_loss"],
        "train_regret_tuned_s": res["best_loss"],
        "test_regret_default_s": round(held_out.regret(DEFAULT_PARAMS), 3),
        "test_regret_tuned_s": round(held_out.regret(res["optimized_parameters"]), 3),
        "elapsed_s": res["elapsed_sec"],
        "meaning": "mean extra seconds a simulated driver loses vs the best free bay",
    }
    with open(os.path.join(os.path.dirname(__file__), "..", "soft_computing", "fuzzy_tuning_metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    print(json.dumps(metrics, indent=2))
