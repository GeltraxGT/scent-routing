"""Tests for scent_routing.core (Slice A).  Stdlib unittest only."""

import math
import unittest

from scent_routing import Backend, ScentRouter
from scent_routing.core import FAILURE_FACTOR, INITIAL_TRAIL


def two(**kwargs):
    return ScentRouter([Backend("a"), Backend("b")], **kwargs)


class TestDeposit(unittest.TestCase):
    def test_initial_trails_and_uniform_probabilities(self):
        r = two()
        self.assertEqual(r.trails(), {"a": INITIAL_TRAIL, "b": INITIAL_TRAIL})
        self.assertAlmostEqual(r.probabilities()["a"], 0.5)
        self.assertAlmostEqual(r.probabilities()["b"], 0.5)

    def test_deposit_formula_exact(self):
        # deposit * 50 / max(latency, 1): 50ms -> +1, 10ms -> +5, 500ms -> +0.1
        r = two(deposit=1.0)
        r.record("a", 50.0)
        self.assertAlmostEqual(r.trails()["a"], 2.0)
        r.record("a", 10.0)
        self.assertAlmostEqual(r.trails()["a"], 7.0)
        r.record("b", 500.0)
        self.assertAlmostEqual(r.trails()["b"], 1.1)
        # Sub-1ms latency is clamped to 1ms, not infinite deposit.
        r.record("b", 0.0)
        self.assertAlmostEqual(r.trails()["b"], 1.1 + 50.0)

    def test_deposit_scales_with_deposit_parameter(self):
        r = two(deposit=2.0)
        r.record("a", 50.0)
        self.assertAlmostEqual(r.trails()["a"], 3.0)

    def test_deposit_favours_fast_paths(self):
        r = two(exploration=0.0)
        for _ in range(20):
            r.record("a", 10.0)    # fast
            r.record("b", 200.0)   # slow
        probs = r.probabilities()
        self.assertGreater(probs["a"], 0.9)
        self.assertGreater(probs["a"], probs["b"])
        picks = [r.choose() for _ in range(200)]
        self.assertGreater(picks.count("a"), picks.count("b") * 4)


class TestEvaporation(unittest.TestCase):
    def test_tick_decays_geometrically(self):
        r = two(evaporation=0.02)
        r.record("a", 50.0)  # trail a = 2.0
        r.tick()
        self.assertAlmostEqual(r.trails()["a"], 2.0 * 0.98)
        self.assertAlmostEqual(r.trails()["b"], 0.98)
        r.tick(dt=10.0)
        self.assertAlmostEqual(r.trails()["a"], 2.0 * 0.98 ** 11)

    def test_tick_zero_dt_is_noop_and_zero_evaporation_never_decays(self):
        r = two(evaporation=0.5)
        r.tick(dt=0.0)
        self.assertEqual(r.trails(), {"a": 1.0, "b": 1.0})
        r2 = two(evaporation=0.0)
        r2.tick(dt=1000.0)
        self.assertEqual(r2.trails(), {"a": 1.0, "b": 1.0})

    def test_evaporation_floor(self):
        r = two(evaporation=0.5)  # default min_trail=0.01
        for _ in range(100):
            r.tick()
        self.assertEqual(r.trails(), {"a": 0.01, "b": 0.01})
        # Still routable at the floor.
        self.assertIn(r.choose(), ("a", "b"))

    def test_custom_min_trail_floor(self):
        r = two(evaporation=0.9, min_trail=0.25)
        r.tick(dt=50.0)
        self.assertEqual(r.trails()["a"], 0.25)

    def test_evaporation_lets_stale_winner_fade(self):
        r = two(evaporation=0.1, exploration=0.0)
        for _ in range(10):
            r.record("a", 10.0)
        self.assertGreater(r.probabilities()["a"], 0.95)
        for _ in range(200):
            r.tick()
        # Both decay to the floor, so the stale advantage disappears.
        self.assertAlmostEqual(r.probabilities()["a"], 0.5, places=6)


class TestCongestion(unittest.TestCase):
    def test_congestion_repels(self):
        r = two(exploration=0.0)
        r.set_load("a", 9)  # desirability 1/(1+9) = 0.1 vs b's 1.0
        probs = r.probabilities()
        self.assertAlmostEqual(probs["a"], 0.1 / 1.1)
        self.assertLess(probs["a"], probs["b"])
        r.set_load("a", 0)
        self.assertAlmostEqual(r.probabilities()["a"], 0.5)

    def test_congestion_scales_with_capacity(self):
        # Same in-flight, double capacity -> half the congestion penalty.
        r = ScentRouter(
            [Backend("small", capacity=1.0), Backend("big", capacity=2.0)],
            exploration=0.0,
        )
        r.set_load("small", 10)
        r.set_load("big", 10)
        probs = r.probabilities()
        self.assertGreater(probs["big"], probs["small"])
        # weights: small 1/11, big 1/6
        self.assertAlmostEqual(probs["big"], (1 / 6) / (1 / 6 + 1 / 11))

    def test_congestion_can_outweigh_trail(self):
        r = two(exploration=0.0)
        for _ in range(5):
            r.record("a", 10.0)  # strong trail on a
        self.assertGreater(r.probabilities()["a"], 0.9)
        r.set_load("a", 1000)
        self.assertLess(r.probabilities()["a"], r.probabilities()["b"])


class TestExplorationAndFailure(unittest.TestCase):
    def test_exploration_floor_in_probabilities(self):
        r = two(exploration=0.05)
        for _ in range(100):
            r.record("a", 1.0)  # overwhelming trail on a
        probs = r.probabilities()
        self.assertGreaterEqual(probs["b"], 0.05 / 2 - 1e-12)
        self.assertLessEqual(probs["a"], 1.0 - 0.05 / 2 + 1e-12)

    def test_exploration_actually_picks_the_loser_sometimes(self):
        r = two(exploration=0.2, seed=7)
        for _ in range(100):
            r.record("a", 1.0)
        picks = [r.choose() for _ in range(1000)]
        # ~10% of picks are exploration onto b; allow a wide band.
        self.assertGreater(picks.count("b"), 40)
        self.assertLess(picks.count("b"), 200)

    def test_failure_repellent(self):
        r = two()
        r.record("a", 50.0)  # trail 2.0
        r.record("a", 50.0, success=False)
        self.assertAlmostEqual(r.trails()["a"], 2.0 * FAILURE_FACTOR)
        r.record("a", 50.0, success=False)
        self.assertAlmostEqual(r.trails()["a"], 0.5)
        self.assertLess(r.probabilities()["a"], r.probabilities()["b"])

    def test_failure_never_kills_path(self):
        r = two()
        for _ in range(100):
            r.record("a", 10.0, success=False)
        self.assertEqual(r.trails()["a"], 0.01)  # min_trail floor

    def test_recovered_backend_rediscovered(self):
        # b fails repeatedly until it sits at the floor; a dominates.
        r = two(exploration=0.1, seed=3)
        for _ in range(50):
            r.record("b", 10.0, success=False)
            r.record("a", 10.0)
        self.assertEqual(r.trails()["b"], 0.01)
        # Exploration floor keeps b reachable...
        self.assertGreaterEqual(r.probabilities()["b"], 0.05 - 1e-12)
        picks = [r.choose() for _ in range(500)]
        self.assertIn("b", picks)
        # ...and once b recovers and answers fast, its trail and share grow.
        before = r.probabilities()["b"]
        for _ in range(20):
            r.record("b", 10.0)
        self.assertGreater(r.probabilities()["b"], before)
        self.assertGreater(r.trails()["b"], 1.0)


class TestDeterminismAndProbabilities(unittest.TestCase):
    def test_deterministic_given_seed(self):
        def run(seed):
            r = ScentRouter(
                [Backend("a"), Backend("b"), Backend("c")], seed=seed
            )
            out = []
            for i in range(200):
                pick = r.choose()
                out.append(pick)
                r.record(pick, 10.0 + (i % 7) * 15.0, success=(i % 13 != 0))
                if i % 10 == 0:
                    r.tick()
            return out

        self.assertEqual(run(42), run(42))
        self.assertNotEqual(run(42), run(43))

    def test_probabilities_sum_to_one(self):
        r = ScentRouter(
            [Backend("a"), Backend("b"), Backend("c"), Backend("d")],
            exploration=0.07,
        )
        r.record("a", 5.0)
        r.record("b", 900.0, success=False)
        r.set_load("c", 30)
        r.tick(dt=3.0)
        for exclude in [(), ("a",), ("a", "d")]:
            probs = r.probabilities(exclude=exclude)
            self.assertAlmostEqual(sum(probs.values()), 1.0, places=12)
            self.assertTrue(all(0.0 < p <= 1.0 for p in probs.values()))
            for bid in exclude:
                self.assertNotIn(bid, probs)

    def test_single_backend(self):
        r = ScentRouter([Backend("only")])
        self.assertEqual(r.choose(), "only")
        self.assertEqual(r.probabilities(), {"only": 1.0})


class TestExclusion(unittest.TestCase):
    def test_exclude_never_chosen(self):
        r = ScentRouter([Backend("a"), Backend("b"), Backend("c")], seed=1)
        picks = {r.choose(exclude=("a", "b")) for _ in range(50)}
        self.assertEqual(picks, {"c"})
        self.assertEqual(set(r.probabilities(exclude=["a"])), {"b", "c"})

    def test_exclude_all_raises(self):
        r = two()
        with self.assertRaises(ValueError):
            r.choose(exclude=("a", "b"))
        with self.assertRaises(ValueError):
            r.probabilities(exclude=("b", "a"))

    def test_exclude_unknown_raises(self):
        r = two()
        with self.assertRaises(ValueError):
            r.choose(exclude=("nope",))


class TestValidation(unittest.TestCase):
    def test_empty_and_duplicate_backends(self):
        with self.assertRaises(ValueError):
            ScentRouter([])
        with self.assertRaises(ValueError):
            ScentRouter([Backend("a"), Backend("a")])
        with self.assertRaises(ValueError):
            ScentRouter(["a"])  # not a Backend

    def test_backend_field_validation(self):
        for kwargs in [
            {"id": ""},
            {"id": "a", "base_latency_ms": 0},
            {"id": "a", "base_latency_ms": -5},
            {"id": "a", "capacity": 0},
            {"id": "a", "capacity": -1},
            {"id": "a", "capacity": math.inf},
        ]:
            with self.assertRaises(ValueError, msg=str(kwargs)):
                Backend(**kwargs)

    def test_parameter_ranges(self):
        bad = [
            {"evaporation": -0.1},
            {"evaporation": 1.0},
            {"evaporation": 2.0},
            {"exploration": -0.1},
            {"exploration": 1.1},
            {"deposit": 0},
            {"deposit": -1},
            {"alpha": -1},
            {"beta": -0.5},
            {"congestion_penalty": -1},
            {"min_trail": 0},
            {"reference_latency_ms": 0},
            {"evaporation": math.nan},
        ]
        for kwargs in bad:
            with self.assertRaises(ValueError, msg=str(kwargs)):
                two(**kwargs)
        # Boundary values that must be accepted.
        two(evaporation=0.0, exploration=0.0, alpha=0.0, beta=0.0,
            congestion_penalty=0.0)
        two(exploration=1.0)

    def test_unknown_backend_operations(self):
        r = two()
        with self.assertRaises(ValueError):
            r.record("nope", 10.0)
        with self.assertRaises(ValueError):
            r.set_load("nope", 1)

    def test_bad_latency_dt_and_load(self):
        r = two()
        for latency in [-1.0, math.inf, math.nan]:
            with self.assertRaises(ValueError):
                r.record("a", latency)
            with self.assertRaises(ValueError):
                r.record("a", latency, success=False)
        with self.assertRaises(ValueError):
            r.tick(dt=-1.0)
        with self.assertRaises(ValueError):
            r.set_load("a", -1)
        with self.assertRaises(ValueError):
            r.set_load("a", 1.5)

    def test_trails_returns_a_copy(self):
        r = two()
        snapshot = r.trails()
        snapshot["a"] = 999.0
        self.assertEqual(r.trails()["a"], INITIAL_TRAIL)


if __name__ == "__main__":
    unittest.main()
