"""
Module 4: Fuzzy Logic-Based Dynamic Parking Pricing Engine
==========================================================
Replaces fixed flat-rate parking billing with an intelligent, demand-responsive
tariff multiplier M_p in [0.70, 2.50] based on:
1. Current lot occupancy percentage (0% to 100%).
2. Demand booking momentum / velocity (delta bookings / time).
3. Time-of-day peak index (0 to 24 hours).
4. Parking duration (short-term vs long-stay discount).
"""

from __future__ import annotations
import numpy as np
import skfuzzy as fuzz
from skfuzzy import control as ctrl
from datetime import datetime
from typing import Dict, Any, Tuple


class FuzzyDynamicPricingEngine:
    """Computes demand-aware parking tariffs using Fuzzy Inference."""

    BASE_RATES = {
        'car': 50.0,
        'bike': 20.0,
        'truck': 100.0
    }

    def __init__(self):
        self._build_pricing_fis()

    def _build_pricing_fis(self):
        # 1. Universes of Discourse
        # Occupancy percentage (0 to 100%)
        self.occupancy = ctrl.Antecedent(np.arange(0, 101, 1), 'occupancy')
        # Demand momentum (-10 to +15 bookings/30min)
        self.demand = ctrl.Antecedent(np.arange(-10, 16, 1), 'demand')
        # Hour of day (0 to 24)
        self.hour = ctrl.Antecedent(np.arange(0, 25, 1), 'hour')

        # Output: Pricing Multiplier (0.70 to 2.50)
        self.multiplier = ctrl.Consequent(np.arange(0.70, 2.51, 0.05), 'multiplier')

        # 2. Membership Functions
        self.occupancy['low'] = fuzz.trapmf(self.occupancy.universe, [0, 0, 30, 50])
        self.occupancy['moderate'] = fuzz.trapmf(self.occupancy.universe, [40, 55, 70, 80])
        self.occupancy['high'] = fuzz.trapmf(self.occupancy.universe, [75, 88, 100, 100])

        self.demand['declining'] = fuzz.trapmf(self.demand.universe, [-10, -10, -3, 0])
        self.demand['steady'] = fuzz.trapmf(self.demand.universe, [-1, 0, 2, 4])
        self.demand['surging'] = fuzz.trapmf(self.demand.universe, [3, 6, 15, 15])

        self.hour['off_peak'] = fuzz.trapmf(self.hour.universe, [0, 0, 6, 8])
        self.hour['normal'] = fuzz.trapmf(self.hour.universe, [7, 9, 16, 18])
        self.hour['peak'] = fuzz.trapmf(self.hour.universe, [16, 18, 21, 23])

        self.multiplier['discount'] = fuzz.trapmf(self.multiplier.universe, [0.70, 0.70, 0.80, 0.90])
        self.multiplier['standard'] = fuzz.trimf(self.multiplier.universe, [0.90, 1.00, 1.15])
        self.multiplier['moderate_surge'] = fuzz.trapmf(self.multiplier.universe, [1.10, 1.25, 1.45, 1.60])
        self.multiplier['high_surge'] = fuzz.trapmf(self.multiplier.universe, [1.50, 1.85, 2.50, 2.50])

        # 3. Rules
        r1 = ctrl.Rule(self.occupancy['high'] & self.demand['surging'], self.multiplier['high_surge'])
        r2 = ctrl.Rule(self.occupancy['high'] & self.hour['peak'], self.multiplier['high_surge'])
        r3 = ctrl.Rule(self.occupancy['moderate'] & self.demand['surging'], self.multiplier['moderate_surge'])
        r4 = ctrl.Rule(self.occupancy['moderate'] & self.hour['normal'], self.multiplier['standard'])
        r5 = ctrl.Rule(self.occupancy['low'] & self.hour['off_peak'], self.multiplier['discount'])
        r6 = ctrl.Rule(self.occupancy['low'] & self.demand['declining'], self.multiplier['discount'])
        r7 = ctrl.Rule(self.occupancy['moderate'] & self.hour['peak'], self.multiplier['moderate_surge'])
        r8 = ctrl.Rule(self.demand['surging'] & self.hour['peak'], self.multiplier['high_surge'])

        self.control_system = ctrl.ControlSystem([r1, r2, r3, r4, r5, r6, r7, r8])
        self.sim = ctrl.ControlSystemSimulation(self.control_system)

    def calculate_multiplier(
        self,
        occupancy_pct: float,
        demand_momentum: float = 2.0,
        hour_of_day: Optional[int] = None
    ) -> Tuple[float, str]:
        """
        Compute dynamic pricing multiplier.

        Returns:
            Tuple of (multiplier in [0.70, 2.50], tariff label).
        """
        if hour_of_day is None:
            hour_of_day = datetime.now().hour

        occ = max(0.0, min(100.0, float(occupancy_pct)))
        dem = max(-10.0, min(15.0, float(demand_momentum)))
        hr = max(0, min(24, int(hour_of_day)))

        try:
            self.sim.input['occupancy'] = occ
            self.sim.input['demand'] = dem
            self.sim.input['hour'] = hr
            self.sim.compute()
            raw_mult = float(self.sim.output.get('multiplier', 1.0))
        except Exception:
            # Fallback formula if edge case arises
            raw_mult = 0.8 + (occ / 100.0) * 1.0

        # Clamping
        multiplier = max(0.70, min(2.50, round(raw_mult, 2)))

        if multiplier <= 0.88:
            label = f"Off-Peak Discount ({multiplier}x)"
        elif multiplier <= 1.10:
            label = "Standard Tariff (1.0x)"
        elif multiplier <= 1.55:
            label = f"Moderate Demand Surge ({multiplier}x)"
        else:
            label = f"High Peak Surge ({multiplier}x)"

        return multiplier, label

    def quote_price(
        self,
        vehicle_type: str = 'car',
        hours: int = 1,
        occupancy_pct: float = 50.0,
        demand_momentum: float = 2.0
    ) -> Dict[str, Any]:
        """
        Compute complete itemized tariff quote for booking or gate ticket.
        """
        v_type = vehicle_type.lower()
        base_rate = self.BASE_RATES.get(v_type, 50.0)
        multiplier, label = self.calculate_multiplier(occupancy_pct, demand_momentum)

        # Duration discount for long stays (> 8 hours gets 10% discount on total)
        duration_factor = 0.90 if hours >= 8 else 1.0

        effective_hourly_rate = round(base_rate * multiplier, 2)
        total_amount = round(effective_hourly_rate * hours * duration_factor, 2)

        return {
            'vehicle_type': v_type,
            'hours': hours,
            'base_rate_per_hour': base_rate,
            'pricing_multiplier': multiplier,
            'tariff_label': label,
            'effective_hourly_rate': effective_hourly_rate,
            'duration_discount_applied': (hours >= 8),
            'total_amount': total_amount
        }

