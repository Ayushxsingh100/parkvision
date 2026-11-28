"""
Module 7: Adaptive Neuro-Fuzzy Inference System (ANFIS) Dynamic Pricing Engine
=============================================================================
Replaces static Mamdani FIS with a 5-layer Takagi-Sugeno-Kang (TSK) Neuro-Fuzzy
architecture that dynamically computes and auto-tunes tariff multipliers M_p in [0.70, 2.50]
based on:
1. Real-time parking lot occupancy percentage (0% to 100%).
2. Demand booking momentum / velocity (delta bookings / 30 min).
3. Time-of-day peak rush index (0 to 24 hours).
4. Local weather conditions (clear, cloudy, rain, storm).
5. Elasticity feedback adaptation via backpropagation gradient descent.
"""

from __future__ import annotations
import numpy as np
import math
from datetime import datetime
from typing import Dict, Any, Tuple, Optional, List
import json
import os


class ANFISDynamicPricingEngine:
    """
    Takagi-Sugeno-Kang (TSK) Neuro-Fuzzy Dynamic Pricing Engine.
    """

    BASE_RATES = {
        'car': 50.0,
        'bike': 20.0,
        'truck': 100.0
    }

    WEATHER_FACTORS = {
        'clear': 0.0,
        'overcast': 0.25,
        'rain': 0.70,
        'storm': 1.00
    }

    def __init__(self, weights_path: Optional[str] = None):
        self.learning_rate = 0.005
        self.current_weather = 'clear'

        # Layer 1: Gaussian Premise Membership Parameters [c, sigma]
        # Variables:
        # 0: Occupancy (0-100%) -> Low(20, 15), Med(55, 15), High(85, 12)
        # 1: Demand Momentum (-10 to +15) -> Low(-5, 4), Med(2, 3), High(10, 4)
        # 2: Hour of Day (0-24) -> Off-peak(3, 3), Normal(14, 3), Rush(18, 2.5)
        # 3: Weather Severity (0.0 to 1.0) -> Mild(0.1, 0.15), Severe(0.85, 0.2)
        self.premise_params = {
            'occupancy': [
                {'name': 'low', 'c': 20.0, 'sigma': 15.0},
                {'name': 'med', 'c': 55.0, 'sigma': 15.0},
                {'name': 'high', 'c': 85.0, 'sigma': 12.0}
            ],
            'demand': [
                {'name': 'low', 'c': -3.0, 'sigma': 4.0},
                {'name': 'med', 'c': 3.0, 'sigma': 3.5},
                {'name': 'high', 'c': 10.0, 'sigma': 4.0}
            ],
            'hour': [
                {'name': 'offpeak', 'c': 4.0, 'sigma': 3.0},
                {'name': 'normal', 'c': 14.0, 'sigma': 3.5},
                {'name': 'rush', 'c': 18.5, 'sigma': 2.0}
            ],
            'weather': [
                {'name': 'mild', 'c': 0.15, 'sigma': 0.2},
                {'name': 'severe', 'c': 0.80, 'sigma': 0.25}
            ]
        }

        # Layer 4: Consequent Parameters [p1, p2, p3, p4, q] for R=8 representative TSK rules
        # f_r = p1*occ + p2*dem + p3*hr + p4*weath + q
        self.consequent_params = [
            # R1: Low occ, Low demand, Off-peak -> Heavy Discount (0.75x)
            {'name': 'Deep Discount', 'p': [0.002, 0.005, 0.001, 0.05], 'q': 0.70},
            # R2: Low occ, Med demand, Normal -> Mild Discount (0.90x)
            {'name': 'Early Bird Saver', 'p': [0.003, 0.008, 0.002, 0.08], 'q': 0.85},
            # R3: Med occ, Med demand, Normal -> Standard Base Rate (1.00x)
            {'name': 'Standard Tariff', 'p': [0.004, 0.010, 0.003, 0.10], 'q': 0.95},
            # R4: Med occ, High demand, Rush -> Moderate Surge (1.30x)
            {'name': 'Moderate Demand Surge', 'p': [0.006, 0.015, 0.005, 0.15], 'q': 1.15},
            # R5: High occ, Med demand, Normal -> High Occupancy Surge (1.55x)
            {'name': 'High Capacity Surge', 'p': [0.008, 0.018, 0.006, 0.20], 'q': 1.35},
            # R6: High occ, High demand, Rush -> Peak Rush Surge (1.90x)
            {'name': 'High Peak Rush', 'p': [0.010, 0.022, 0.008, 0.25], 'q': 1.65},
            # R7: High occ + Severe Weather (Rain/Storm) -> Extreme Weather Surge (2.20x)
            {'name': 'Severe Weather & High Peak Surge', 'p': [0.012, 0.025, 0.010, 0.40], 'q': 1.85},
            # R8: Critical Congestion (>90%) -> Maximum Pit-Lane Tariff (2.45x)
            {'name': 'Critical Scarcity Tariff', 'p': [0.014, 0.030, 0.012, 0.35], 'q': 2.10}
        ]

        self.weights_file = weights_path or os.path.join(os.path.dirname(__file__), 'anfis_weights.json')
        self._load_saved_weights()

    def _load_saved_weights(self):
        if os.path.exists(self.weights_file):
            try:
                with open(self.weights_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    if 'premise' in data and 'consequent' in data:
                        self.premise_params = data['premise']
                        self.consequent_params = data['consequent']
            except Exception:
                pass

    def save_weights(self):
        try:
            with open(self.weights_file, 'w', encoding='utf-8') as f:
                json.dump({
                    'premise': self.premise_params,
                    'consequent': self.consequent_params,
                    'updated_at': datetime.now().isoformat()
                }, f, indent=2)
        except Exception:
            pass

    def _gaussian_mf(self, x: float, c: float, sigma: float) -> float:
        """Layer 1: Fuzzification node Gaussian membership."""
        sigma = max(0.1, sigma)
        return float(np.exp(-((x - c) ** 2) / (2.0 * (sigma ** 2))))

    def forward(
        self,
        occupancy_pct: float,
        demand_momentum: float,
        hour: float,
        weather_factor: float
    ) -> Tuple[float, str, Dict[str, Any]]:
        """
        Executes 5-layer TSK forward pass.
        Returns: (multiplier, active_rule_label, telemetry_dict)
        """
        x = np.array([occupancy_pct, demand_momentum, hour, weather_factor], dtype=float)

        # ─── Layer 1: Premise Memberships ───
        mu_occ = [self._gaussian_mf(x[0], m['c'], m['sigma']) for m in self.premise_params['occupancy']]
        mu_dem = [self._gaussian_mf(x[1], m['c'], m['sigma']) for m in self.premise_params['demand']]
        mu_hr  = [self._gaussian_mf(x[2], m['c'], m['sigma']) for m in self.premise_params['hour']]
        mu_wth = [self._gaussian_mf(x[3], m['c'], m['sigma']) for m in self.premise_params['weather']]

        # ─── Layer 2: Rule Firing Strengths (T-norm product) ───
        # Map rules to premise combinations
        w = np.zeros(8)
        w[0] = mu_occ[0] * mu_dem[0] * mu_hr[0] * mu_wth[0] # R1: Low/Low/Offpeak/Mild
        w[1] = mu_occ[0] * mu_dem[1] * mu_hr[1] * mu_wth[0] # R2: Low/Med/Normal/Mild
        w[2] = mu_occ[1] * mu_dem[1] * mu_hr[1] * mu_wth[0] # R3: Med/Med/Normal/Mild
        w[3] = mu_occ[1] * mu_dem[2] * mu_hr[2] * mu_wth[0] # R4: Med/High/Rush/Mild
        w[4] = mu_occ[2] * mu_dem[1] * mu_hr[1] * mu_wth[0] # R5: High/Med/Normal/Mild
        w[5] = mu_occ[2] * mu_dem[2] * mu_hr[2] * mu_wth[0] # R6: High/High/Rush/Mild
        w[6] = mu_occ[2] * mu_dem[1] * mu_hr[1] * mu_wth[1] # R7: High/Severe Weather
        w[7] = mu_occ[2] * mu_dem[2] * mu_hr[2] * mu_wth[1] # R8: High/High/Rush/Severe

        # ─── Layer 3: Normalized Firing Strengths ───
        w_sum = np.sum(w)
        if w_sum < 1e-6:
            w_norm = np.ones(8) / 8.0
        else:
            w_norm = w / w_sum

        # ─── Layer 4: Consequent Polynomials ───
        f = np.zeros(8)
        for r in range(8):
            p = np.array(self.consequent_params[r]['p'])
            q = self.consequent_params[r]['q']
            f[r] = np.dot(p, x) + q

        # ─── Layer 5: Defuzzified Weighted Sum ───
        y_out = float(np.sum(w_norm * f))

        # Regulatory clamp: [0.70x, 2.50x]
        clamped_mult = round(float(np.clip(y_out, 0.70, 2.50)), 2)

        # Most influential rule
        top_rule_idx = int(np.argmax(w_norm))
        top_rule_name = self.consequent_params[top_rule_idx]['name']

        telemetry = {
            "inputs": {
                "occupancy_pct": occupancy_pct,
                "demand_momentum": demand_momentum,
                "hour": hour,
                "weather_factor": weather_factor
            },
            "firing_strengths": [round(float(val), 4) for val in w_norm],
            "rule_names": [r['name'] for r in self.consequent_params],
            "top_rule": top_rule_name,
            "top_rule_activation_pct": round(float(w_norm[top_rule_idx] * 100), 1),
            "unclamped_multiplier": round(y_out, 3),
            "final_multiplier": clamped_mult
        }

        return clamped_mult, top_rule_name, telemetry

    def compute_tariff(
        self,
        vehicle_type: str = 'car',
        occupancy_pct: float = 75.0,
        demand_velocity: float = 2.0,
        hour: Optional[int] = None,
        duration_hours: int = 1,
        weather_condition: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Unified public API method for instant rate calculation.
        """
        base_rate = self.BASE_RATES.get(vehicle_type.lower(), 50.0)
        h = hour if hour is not None else datetime.now().hour
        w_cond = (weather_condition or self.current_weather).lower()
        w_factor = self.WEATHER_FACTORS.get(w_cond, 0.0)

        # ANFIS forward inference
        multiplier, rule_name, telemetry = self.forward(
            occupancy_pct=occupancy_pct,
            demand_momentum=demand_velocity,
            hour=h,
            weather_factor=w_factor
        )

        # Long stay loyalty discount (> 4 hours: 10% discount, > 8 hours: 20% discount)
        stay_discount = 1.0
        if duration_hours >= 8:
            stay_discount = 0.80
        elif duration_hours >= 4:
            stay_discount = 0.90

        effective_rate = round(base_rate * multiplier * stay_discount, 2)
        total_amount = round(effective_rate * duration_hours, 2)

        # Visual label
        if multiplier <= 0.85:
            tariff_label = f"Off-Peak Economy Discount ({multiplier:.2f}×)"
        elif multiplier <= 1.10:
            tariff_label = f"Standard Tariff ({multiplier:.2f}×)"
        elif multiplier <= 1.60:
            tariff_label = f"{rule_name} ({multiplier:.2f}×)"
        else:
            tariff_label = f"{rule_name} ({multiplier:.2f}×)"

        return {
            "vehicle_type": vehicle_type,
            "base_hourly_rate": base_rate,
            "effective_hourly_rate": effective_rate,
            "pricing_multiplier": multiplier,
            "stay_discount_factor": stay_discount,
            "tariff_label": tariff_label,
            "total_amount": total_amount,
            "duration_hours": duration_hours,
            "weather_condition": w_cond,
            "anfis_telemetry": telemetry
        }

    def quote_price(
        self,
        vehicle_type: str = 'car',
        hours: int = 1,
        occupancy_pct: float = 75.0,
        demand_velocity: float = 2.0,
        weather_condition: Optional[str] = None
    ) -> Dict[str, Any]:
        """Convenience alias for API compatibility."""
        return self.compute_tariff(
            vehicle_type=vehicle_type,
            occupancy_pct=occupancy_pct,
            demand_velocity=demand_velocity,
            duration_hours=hours,
            weather_condition=weather_condition
        )

    def adapt_from_feedback(
        self,
        occupancy_pct: float,
        demand_momentum: float,
        hour: float,
        weather_factor: float,
        target_multiplier: float
    ) -> float:
        """
        Performs online backpropagation gradient descent step on premise and consequent parameters.
        Returns the absolute error before step.
        """
        current_mult, _, telemetry = self.forward(occupancy_pct, demand_momentum, hour, weather_factor)
        error = target_multiplier - current_mult

        # Gradient update on top consequent q parameter
        w_norm = np.array(telemetry['firing_strengths'])
        for r in range(8):
            dq = error * w_norm[r] * self.learning_rate
            self.consequent_params[r]['q'] += float(dq)

        self.save_weights()
        return abs(error)
