"""Tests for scent_routing.sim / cli / bench harness (Slice C).

Baseline-strategy and validation tests run without Slice A's core.
Scent-strategy tests skip cleanly until ``scent_routing.core`` merges;
the coordinator's integration run exercises them for real.
"""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest

from scent_routing import cli, sim
from scent_routing.sim import run_simulation

CORE = sim.core_available()
CONTRACT_KEYS = {
    "strategy", "requests", "mean_latency_ms", "p95_latency_ms",
    "load_shares", "jain_fairness", "adaptation_ticks",
}
SMALL = dict(ticks=600, backends=6, seed=42, hotspot_shift_tick=300)


def load_benchmark():
    path = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "bench", "benchmark.py")
    spec = importlib.util.spec_from_file_location("scent_benchmark", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestValidation(unittest.TestCase):
    def test_unknown_strategy(self):
        with self.assertRaises(ValueError):
            run_simulation("power_of_two_choices")

    def test_invalid_ticks_and_backends(self):
        for kwargs in (dict(ticks=0), dict(ticks=-5), dict(ticks=10.5),
                       dict(backends=0), dict(backends=-1)):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    run_simulation("round_robin", **kwargs)

    def test_invalid_shift(self):
        for shift in (-1, 600, 10_000, 1.5):
            with self.subTest(shift=shift):
                with self.assertRaises(ValueError):
                    run_simulation("round_robin", ticks=600,
                                   hotspot_shift_tick=shift)

    def test_invalid_arrival_rate(self):
        for rate in (0, -1.0):
            with self.assertRaises(ValueError):
                run_simulation("round_robin", arrival_rate=rate)

    @unittest.skipIf(CORE, "core present; scent strategy is available")
    def test_scent_without_core_raises_runtime_error(self):
        with self.assertRaises(RuntimeError):
            run_simulation("scent", **SMALL)


class TestBaselineMetrics(unittest.TestCase):
    def test_metrics_shape(self):
        for strategy in ("round_robin", "least_connections"):
            with self.subTest(strategy=strategy):
                metrics = run_simulation(strategy, **SMALL)
                self.assertEqual(set(metrics), CONTRACT_KEYS)
                self.assertEqual(metrics["strategy"], strategy)
                self.assertGreater(metrics["requests"], 0)
                self.assertGreater(metrics["mean_latency_ms"], 0)
                self.assertGreater(metrics["p95_latency_ms"], 0)
                self.assertEqual(len(metrics["load_shares"]), 6)
                self.assertAlmostEqual(sum(metrics["load_shares"]), 1.0,
                                       places=9)
                self.assertTrue(all(0.0 <= s <= 1.0
                                    for s in metrics["load_shares"]))
                self.assertGreater(metrics["jain_fairness"], 0.0)
                self.assertLessEqual(metrics["jain_fairness"], 1.0)

    def test_determinism_same_seed(self):
        for strategy in ("round_robin", "least_connections"):
            with self.subTest(strategy=strategy):
                self.assertEqual(run_simulation(strategy, **SMALL),
                                 run_simulation(strategy, **SMALL))

    def test_common_random_numbers_across_strategies(self):
        # Same seed => identical arrival stream => identical request count.
        rr = run_simulation("round_robin", **SMALL)
        lc = run_simulation("least_connections", **SMALL)
        self.assertEqual(rr["requests"], lc["requests"])

    def test_different_seed_different_workload(self):
        a = run_simulation("round_robin", **SMALL)
        b = run_simulation("round_robin", **{**SMALL, "seed": 7})
        self.assertNotEqual(
            (a["requests"], a["mean_latency_ms"]),
            (b["requests"], b["mean_latency_ms"]))

    def test_round_robin_shares_near_equal(self):
        metrics = run_simulation("round_robin", **SMALL)
        shares = metrics["load_shares"]
        self.assertLessEqual(max(shares) - min(shares),
                             1.0 / metrics["requests"] + 1e-9)

    def test_single_backend(self):
        metrics = run_simulation("least_connections", ticks=200, backends=1,
                                 seed=42, hotspot_shift_tick=100)
        self.assertEqual(metrics["load_shares"], [1.0])
        self.assertEqual(metrics["jain_fairness"], 1.0)

    def test_adaptation_none_without_shift(self):
        metrics = run_simulation("round_robin", ticks=600,
                                 hotspot_shift_tick=None)
        self.assertIsNone(metrics["adaptation_ticks"])

    def test_adaptation_sanity_with_shift(self):
        for strategy in ("round_robin", "least_connections"):
            with self.subTest(strategy=strategy):
                metrics = run_simulation(strategy, **SMALL)
                adapt = metrics["adaptation_ticks"]
                self.assertTrue(
                    adapt is None
                    or (isinstance(adapt, int) and 0 <= adapt < 300),
                    f"adaptation_ticks={adapt!r}")


@unittest.skipUnless(CORE, "scent_routing.core (Slice A) not merged yet")
class TestScentStrategy(unittest.TestCase):
    def test_metrics_shape_and_shares(self):
        metrics = run_simulation("scent", **SMALL)
        self.assertEqual(set(metrics), CONTRACT_KEYS)
        self.assertAlmostEqual(sum(metrics["load_shares"]), 1.0, places=9)
        self.assertGreater(metrics["jain_fairness"], 0.0)
        self.assertLessEqual(metrics["jain_fairness"], 1.0)

    def test_determinism_same_seed(self):
        self.assertEqual(run_simulation("scent", **SMALL),
                         run_simulation("scent", **SMALL))

    def test_common_random_numbers_with_baselines(self):
        scent = run_simulation("scent", **SMALL)
        rr = run_simulation("round_robin", **SMALL)
        self.assertEqual(scent["requests"], rr["requests"])

    def test_scent_beats_round_robin_on_heterogeneous_backends(self):
        scent = run_simulation("scent")
        rr = run_simulation("round_robin")
        self.assertLess(scent["mean_latency_ms"], rr["mean_latency_ms"])

    def test_adaptation_sanity(self):
        metrics = run_simulation("scent")
        adapt = metrics["adaptation_ticks"]
        self.assertTrue(
            adapt is None or (isinstance(adapt, int) and 0 <= adapt < 1500),
            f"adaptation_ticks={adapt!r}")

    def test_no_evaporation_adapts_worse(self):
        # Trails that never evaporate cannot forget the pre-shift world.
        frozen = run_simulation("scent", evaporation=0.0)
        normal = run_simulation("scent")
        self.assertGreater(frozen["mean_latency_ms"],
                           normal["mean_latency_ms"])


class TestCli(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_invalid_subcommand_exits_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["frobnicate"])
        self.assertEqual(ctx.exception.code, 2)

    def test_invalid_ticks_returns_2(self):
        code, _, err = self.run_cli(["demo", "--ticks", "0"])
        self.assertEqual(code, 2)
        self.assertIn("invalid", err)

    def test_demo(self):
        code, out, err = self.run_cli(["demo", "--ticks", "200"])
        if CORE:
            self.assertEqual(code, 0)
            for strategy in sim.STRATEGIES:
                self.assertIn(strategy, out)
        else:
            self.assertEqual(code, 1)
            self.assertIn("core", err)

    def test_bench(self):
        code, out, _ = self.run_cli(["bench", "--ticks", "200", "--no-shift"])
        if CORE:
            self.assertEqual(code, 0)
            self.assertIn("mean_ms", out)
        else:
            self.assertEqual(code, 1)


class TestBenchmarkHarness(unittest.TestCase):
    def test_benchmark_refuses_or_writes_real_results(self):
        benchmark = load_benchmark()
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "results.json")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                code = benchmark.main(
                    ["--ticks", "200", "--seeds", "42",
                     "--output", output])
            if CORE:
                self.assertEqual(code, 0)
                with open(output, encoding="utf-8") as fh:
                    results = json.load(fh)
                self.assertEqual(set(results["strategies"]),
                                 set(sim.STRATEGIES))
                self.assertIn("evaporation", results["sensitivity"])
                self.assertIn("exploration", results["sensitivity"])
            else:
                # No core => no fabricated results file.
                self.assertEqual(code, 1)
                self.assertFalse(os.path.exists(output))


if __name__ == "__main__":
    unittest.main()
