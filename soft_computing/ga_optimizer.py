"""
Module 2: Genetic Algorithm for Multi-Vehicle Parking Allocation
================================================================
Optimizes combinatorial batch allocation of N arriving vehicles to M available
parking slots (M >= N), maximizing total fuzzy suitability while minimizing
pedestrian walking distance and completely preventing duplicate assignments.
"""

from __future__ import annotations
import random
import copy
from typing import List, Dict, Any, Tuple, Optional
import time


class GeneticParkingOptimizer:
    """Evolutionary batch optimizer for parking space allocation."""

    def __init__(
        self,
        population_size: int = 50,
        generations: int = 40,
        crossover_rate: float = 0.85,
        mutation_rate: float = 0.12,
        tournament_size: int = 3,
        elitism_count: int = 2,
        w1: float = 1.0,
        w2: float = 0.35,
    ):
        self.pop_size = population_size
        self.generations = generations
        self.cx_rate = crossover_rate
        self.mut_rate = mutation_rate
        self.tourn_size = tournament_size
        self.elitism = elitism_count
        self.w1 = w1  # weight for fuzzy suitability
        self.w2 = w2  # penalty weight for walking distance

    def optimize(
        self,
        vehicles: List[Dict[str, Any]],
        available_slots: List[Dict[str, Any]],
        suitability_matrix: Optional[Dict[Tuple[str, int], float]] = None
    ) -> Dict[str, Any]:
        """
        Execute Genetic Algorithm optimization.

        Args:
            vehicles: List of vehicle dicts [{'id': 'v1', 'type': 'car', ...}, ...]
            available_slots: List of slot dicts [{'id': 1, 'slot_index': 0, 'walking_distance_m': 12.0, ...}, ...]
            suitability_matrix: Precomputed mapping of (vehicle_id, slot_id) -> score

        Returns:
            Dictionary with optimal assignments, fitness score, and execution stats.
        """
        t0 = time.perf_counter()
        N = len(vehicles)
        M = len(available_slots)

        if N == 0:
            return {'allocations': [], 'total_fitness': 0.0, 'elapsed_ms': 0.0, 'generations': 0}

        if M < N:
            # More vehicles than available slots: allocate to as many as possible
            vehicles = vehicles[:M]
            N = M

        slot_ids = [int(s['id']) for s in available_slots]
        slot_dist_map = {int(s['id']): float(s.get('walking_distance_m', 30.0)) for s in available_slots}

        # 1. Initialize Population
        population: List[List[int]] = []
        for _ in range(self.pop_size):
            # Sample N distinct slot IDs without replacement (guarantees no duplicates initially)
            individual = random.sample(slot_ids, N)
            population.append(individual)

        best_individual: Optional[List[int]] = None
        best_fitness = -float('inf')
        convergence_history: List[float] = []

        # 2. Evolutionary Loop
        for gen in range(self.generations):
            # Evaluate Fitness
            fitnesses = [
                self._evaluate_fitness(ind, vehicles, slot_dist_map, suitability_matrix)
                for ind in population
            ]

            # Track generation best
            for idx, fit in enumerate(fitnesses):
                if fit > best_fitness:
                    best_fitness = fit
                    best_individual = list(population[idx])

            convergence_history.append(round(best_fitness, 2))

            # Elitism: retain top individuals
            ranked_indices = sorted(range(len(fitnesses)), key=lambda i: fitnesses[i], reverse=True)
            next_pop = [list(population[i]) for i in ranked_indices[:self.elitism]]

            # Breeding loop
            while len(next_pop) < self.pop_size:
                # Tournament Selection
                p1 = self._tournament_select(population, fitnesses)
                p2 = self._tournament_select(population, fitnesses)

                # Crossover
                if random.random() < self.cx_rate and N > 1:
                    c1, c2 = self._crossover_ox(p1, p2, slot_ids)
                else:
                    c1, c2 = list(p1), list(p2)

                # Mutation
                if random.random() < self.mut_rate:
                    self._mutate(c1, slot_ids)
                if random.random() < self.mut_rate:
                    self._mutate(c2, slot_ids)

                next_pop.append(c1)
                if len(next_pop) < self.pop_size:
                    next_pop.append(c2)

            population = next_pop

        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        # Construct final allocation mapping
        allocations = []
        slot_lookup = {int(s['id']): s for s in available_slots}
        if best_individual:
            for v_idx, slot_id in enumerate(best_individual):
                v = vehicles[v_idx]
                s = slot_lookup.get(slot_id, {})
                suit_score = (
                    suitability_matrix.get((v.get('id', str(v_idx)), slot_id), 75.0)
                    if suitability_matrix else 75.0
                )
                allocations.append({
                    'vehicle_id': v.get('id', f'veh_{v_idx}'),
                    'plate': v.get('plate', 'UNKNOWN'),
                    'vehicle_type': v.get('type', 'car'),
                    'slot_id': slot_id,
                    'slot_index': s.get('slot_index', slot_id - 1),
                    'camera_id': s.get('camera_id', 'cam2'),
                    'suitability_score': round(suit_score, 1),
                    'walking_distance_m': s.get('walking_distance_m', 0.0),
                })

        return {
            'allocations': allocations,
            'total_fitness': round(best_fitness, 2),
            'generations': self.generations,
            'elapsed_ms': round(elapsed_ms, 2),
            'convergence_history': convergence_history
        }

    def _evaluate_fitness(
        self,
        individual: List[int],
        vehicles: List[Dict[str, Any]],
        slot_dist_map: Dict[int, float],
        suitability_matrix: Optional[Dict[Tuple[str, int], float]]
    ) -> float:
        """Calculate fitness = sum(w1 * suitability - w2 * distance) - duplicate_penalty."""
        fitness = 0.0
        seen = set()
        duplicates = 0

        for i, slot_id in enumerate(individual):
            if slot_id in seen:
                duplicates += 1
            seen.add(slot_id)

            v_id = vehicles[i].get('id', str(i))
            suit = (
                suitability_matrix.get((v_id, slot_id), 70.0)
                if suitability_matrix else 70.0
            )
            dist = slot_dist_map.get(slot_id, 30.0)
            fitness += (self.w1 * suit) - (self.w2 * dist)

        if duplicates > 0:
            fitness -= (duplicates * 500.0)  # Heavy constraint penalty
        return fitness

    def _tournament_select(self, population: List[List[int]], fitnesses: List[float]) -> List[int]:
        candidates = random.sample(range(len(population)), min(self.tourn_size, len(population)))
        best_cand = max(candidates, key=lambda i: fitnesses[i])
        return population[best_cand]

    def _crossover_ox(self, p1: List[int], p2: List[int], all_slots: List[int]) -> Tuple[List[int], List[int]]:
        """Order Crossover (OX) adapted for distinct slot assignment preservation."""
        N = len(p1)
        if N <= 1:
            return list(p1), list(p2)

        pt1 = random.randint(0, N - 2)
        pt2 = random.randint(pt1 + 1, N - 1)

        def make_child(parent_a, parent_b):
            child = [None] * N
            # Copy segment from parent_a
            child[pt1:pt2 + 1] = parent_a[pt1:pt2 + 1]
            copied = set(child[pt1:pt2 + 1])

            # Fill remaining from parent_b
            b_pool = [x for x in parent_b if x not in copied]
            # If parent_b pool is insufficient, draw from remaining valid all_slots
            extra_pool = [x for x in all_slots if x not in copied and x not in b_pool]
            fill_pool = b_pool + extra_pool

            fill_idx = 0
            for i in range(N):
                if child[i] is None:
                    if fill_idx < len(fill_pool):
                        child[i] = fill_pool[fill_idx]
                        fill_idx += 1
                    else:
                        child[i] = random.choice(all_slots)
            return child

        return make_child(p1, p2), make_child(p2, p1)

    def _mutate(self, individual: List[int], all_slots: List[int]) -> None:
        """Mutate individual via slot swap or unused slot replacement."""
        N = len(individual)
        if N == 0:
            return

        mode = random.random()
        if mode < 0.6 and N > 1:
            # Swap Mutation
            i, j = random.sample(range(N), 2)
            individual[i], individual[j] = individual[j], individual[i]
        else:
            # Replacement Mutation with an unallocated slot
            allocated = set(individual)
            unallocated = [s for s in all_slots if s not in allocated]
            if unallocated:
                target_idx = random.randint(0, N - 1)
                individual[target_idx] = random.choice(unallocated)

