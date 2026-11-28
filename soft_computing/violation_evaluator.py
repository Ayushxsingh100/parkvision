"""
Module 5: Fuzzy Logic-Based Speed Violation Severity Assessment
================================================================
Replaces brittle binary speed thresholding with an intelligent fuzzy classifier
that decouples raw speed measurements from evidentiary confidence.
Prevents false-positive citations caused by tracking noise or camera perspective jitter.
"""

from __future__ import annotations
import numpy as np
import skfuzzy as fuzz
from skfuzzy import control as ctrl
from typing import Dict, Any, Tuple


class FuzzyViolationEvaluator:
    """Evaluates speed violation severity and evidentiary reliability."""

    def __init__(self, speed_limit_kmph: float = 15.0):
        self.speed_limit = float(speed_limit_kmph)
        self._build_violation_fis()

    def _build_violation_fis(self):
        # 1. Universes of Discourse
        # Delta speed (km/h over limit, -10 to +30)
        self.delta_v = ctrl.Antecedent(np.arange(-10, 31, 0.5), 'delta_v')
        # Measurement quality Qm (0.0 to 1.0)
        self.quality = ctrl.Antecedent(np.arange(0.0, 1.01, 0.05), 'quality')

        # Output: Violation Severity Index (0 to 100)
        self.severity = ctrl.Consequent(np.arange(0, 101, 1), 'severity')

        # 2. Membership Functions
        self.delta_v['safe'] = fuzz.trapmf(self.delta_v.universe, [-10, -10, -1, 1])
        self.delta_v['marginal'] = fuzz.trimf(self.delta_v.universe, [0.5, 3.0, 6.0])
        self.delta_v['excessive'] = fuzz.trimf(self.delta_v.universe, [4.5, 8.0, 14.0])
        self.delta_v['dangerous'] = fuzz.trapmf(self.delta_v.universe, [12.0, 18.0, 30.0, 30.0])

        self.quality['noisy'] = fuzz.trapmf(self.quality.universe, [0.0, 0.0, 0.35, 0.55])
        self.quality['acceptable'] = fuzz.trimf(self.quality.universe, [0.45, 0.65, 0.85])
        self.quality['pristine'] = fuzz.trapmf(self.quality.universe, [0.75, 0.90, 1.0, 1.0])

        self.severity['none'] = fuzz.trapmf(self.severity.universe, [0, 0, 15, 25])
        self.severity['advisory'] = fuzz.trimf(self.severity.universe, [20, 35, 50])
        self.severity['moderate'] = fuzz.trimf(self.severity.universe, [45, 65, 80])
        self.severity['aggravated'] = fuzz.trapmf(self.severity.universe, [75, 90, 100, 100])

        # 3. Rules
        r1 = ctrl.Rule(self.delta_v['safe'], self.severity['none'])
        r2 = ctrl.Rule(self.delta_v['marginal'] & self.quality['noisy'], self.severity['none'])
        r3 = ctrl.Rule(self.delta_v['marginal'] & (self.quality['acceptable'] | self.quality['pristine']), self.severity['advisory'])
        r4 = ctrl.Rule(self.delta_v['excessive'] & self.quality['noisy'], self.severity['advisory'])
        r5 = ctrl.Rule(self.delta_v['excessive'] & self.quality['acceptable'], self.severity['moderate'])
        r6 = ctrl.Rule(self.delta_v['excessive'] & self.quality['pristine'], self.severity['moderate'])
        r7 = ctrl.Rule(self.delta_v['dangerous'] & (self.quality['acceptable'] | self.quality['pristine']), self.severity['aggravated'])
        r8 = ctrl.Rule(self.delta_v['dangerous'] & self.quality['noisy'], self.severity['moderate'])

        self.control_system = ctrl.ControlSystem([r1, r2, r3, r4, r5, r6, r7, r8])
        self.sim = ctrl.ControlSystemSimulation(self.control_system)

    def evaluate_violation(
        self,
        estimated_speed: float,
        track_confidence: float = 0.85,
        trajectory_consistency: float = 0.90
    ) -> Dict[str, Any]:
        """
        Evaluate speed against limit and return detailed violation classification.
        """
        delta = round(float(estimated_speed) - self.speed_limit, 2)
        q_metric = max(0.0, min(1.0, float(track_confidence) * float(trajectory_consistency)))

        if delta <= 0.0:
            return {
                'estimated_speed': round(estimated_speed, 1),
                'speed_limit': self.speed_limit,
                'delta_speed': delta,
                'severity_index': 0.0,
                'severity_label': 'Safe',
                'evidentiary_confidence': round(q_metric, 2),
                'is_certified_citation': False,
                'fine_amount': 0.0,
                'advisory_message': f'Speed normal: {estimated_speed:.1f} km/h (limit: {self.speed_limit:.0f})'
            }

        try:
            self.sim.input['delta_v'] = max(-10.0, min(30.0, delta))
            self.sim.input['quality'] = q_metric
            self.sim.compute()
            severity_val = float(self.sim.output.get('severity', 30.0))
        except Exception:
            severity_val = 30.0 if delta < 5 else (60.0 if delta < 12 else 85.0)

        # Classify severity label & determine fine
        if severity_val < 25.0:
            label = 'Safe / Negligible'
            fine = 0.0
            is_certified = False
            msg = f"Marginal delta ({delta:+.1f} km/h), within measurement tolerance."
        elif severity_val < 50.0:
            label = 'Advisory Warning'
            fine = 0.0
            is_certified = False
            msg = f"Driver exceeded limit by {delta:.1f} km/h. Advisory warning issued (no fine)."
        elif severity_val < 78.0:
            label = 'Moderate Violation'
            fine = 500.0
            is_certified = (q_metric >= 0.65)
            msg = f"Overspeed confirmed: {estimated_speed:.1f} km/h (+{delta:.1f} km/h over limit)."
        else:
            label = 'Aggravated Violation'
            fine = 1500.0
            is_certified = (q_metric >= 0.65)
            msg = f"High-risk speeding: {estimated_speed:.1f} km/h (+{delta:.1f} km/h over limit)."

        return {
            'estimated_speed': round(estimated_speed, 1),
            'speed_limit': self.speed_limit,
            'delta_speed': delta,
            'severity_index': round(severity_val, 1),
            'severity_label': label,
            'evidentiary_confidence': round(q_metric, 2),
            'is_certified_citation': is_certified,
            'fine_amount': fine,
            'advisory_message': msg
        }

