#!/usr/bin/env python3
"""Benchmark harness for Scent Routing (Slice C).

Runs all three strategies over several seeds (common random numbers per
seed: identical arrivals and per-request noise across strategies), plus
a one-at-a-time sensitivity sweep of the scent router's evaporation and
exploration parameters, and writes ``bench/results.json``.

Honesty rules:
- Results are only ever written from a real run against Slice A's
  ``scent_routing.core``.  If the core is not present in the tree, this
  script exits 1 and writes nothing -- no fabricated numbers.
- The output records its full parameter set and per-seed metrics, so
  anyone can reproduce or challenge it.  No timestamp is embedded, so
  re-running with the same parameters yields identical JSON.
- This is a simulation with a documented workload model (see
  ``scent_routing/sim.py``), not a production measurement.  Parameter
  sensitivity is part of the result, not a footnote: evaporation and
  exploration materially change adaptation.

Usage: ``python3 bench/benchmark.py [--ticks N] [--seeds 42,7,...]
[--backends B] [--output PATH]``
Exit codes: 0 success, 2 invalid input, 1 runtime failure (incl. core
not yet merged).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scent_routing.sim import (  # noqa: E402
    DEFAULT_ARRIVAL_RATE,
    STRATEGIES,
    core_available,
    run_simulation,
)

DEFAULT_SEEDS = (42, 7, 123, 2024, 99)
EVAPORATION_SWEEP = (0.0, 0.005, 0.02, 0.05, 0.1)
EXPLORATION_SWEEP = (0.0, 0.02, 0.05, 0.15)


def _aggregate(per_seed: list[dict]) -> dict:
    def mean(key):
        return sum(m[key] for m in per_seed) / len(per_seed)

    adaptations = [m["adaptation_ticks"] for m in per_seed
                   if m["adaptation_ticks"] is not None]
    return {
        "mean_latency_ms": mean("mean_latency_ms"),
        "p95_latency_ms": mean("p95_latency_ms"),
        "jain_fairness": mean("jain_fairness"),
        "adaptation_ticks": (sum(adaptations) / len(adaptations)
                             if adaptations else None),
        "adaptation_observed_in_seeds": len(adaptations),
        "seeds": len(per_seed),
    }


def run_benchmark(ticks: int, backends: int, seeds) -> dict:
    shift = ticks // 2
    strategies = {}
    for strategy in STRATEGIES:
        per_seed = [
            run_simulation(strategy, ticks=ticks, backends=backends,
                           seed=seed, hotspot_shift_tick=shift)
            for seed in seeds
        ]
        strategies[strategy] = {
            "per_seed": per_seed,
            "aggregate": _aggregate(per_seed),
        }
    sensitivity = {
        "evaporation": [
            {"value": value,
             "metrics": run_simulation(
                 "scent", ticks=ticks, backends=backends, seed=seeds[0],
                 hotspot_shift_tick=shift, evaporation=value)}
            for value in EVAPORATION_SWEEP
        ],
        "exploration": [
            {"value": value,
             "metrics": run_simulation(
                 "scent", ticks=ticks, backends=backends, seed=seeds[0],
                 hotspot_shift_tick=shift, exploration=value)}
            for value in EXPLORATION_SWEEP
        ],
    }
    return {
        "benchmark": "scent-routing simulation (not production)",
        "params": {
            "ticks": ticks,
            "backends": backends,
            "hotspot_shift_tick": shift,
            "seeds": list(seeds),
            "arrival_rate_per_tick": DEFAULT_ARRIVAL_RATE,
            "sensitivity_seed": seeds[0],
            "router_defaults": {
                "evaporation": 0.02, "deposit": 1.0, "exploration": 0.05,
                "alpha": 1.0, "beta": 1.0, "congestion_penalty": 1.0,
            },
        },
        "strategies": strategies,
        "sensitivity": sensitivity,
        "notes": [
            "Workload model and metric definitions: scent_routing/sim.py "
            "module docstring.",
            "Common random numbers: per seed, all strategies see identical "
            "arrivals and per-request noise.",
            "jain_fairness is capacity-normalised (load proportional to "
            "capacity scores 1.0), not raw-share Jain.",
            "adaptation_ticks measures convergence to each strategy's own "
            "post-shift steady state; read it next to mean latency.",
            "Simulation only. Parameter sensitivity above is part of the "
            "result; defaults are not claimed optimal.",
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the Scent Routing benchmark and write results.json")
    parser.add_argument("--ticks", type=int, default=3000)
    parser.add_argument("--backends", type=int, default=6)
    parser.add_argument("--seeds", default=",".join(map(str, DEFAULT_SEEDS)),
                        help="comma-separated seeds")
    parser.add_argument("--output", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "results.json"))
    args = parser.parse_args(argv)

    try:
        seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    except ValueError:
        print(f"benchmark: invalid --seeds {args.seeds!r}", file=sys.stderr)
        return 2
    if not seeds or args.ticks < 2 or args.backends < 1:
        print("benchmark: need >=1 seed, ticks >= 2, backends >= 1",
              file=sys.stderr)
        return 2
    if not core_available():
        print("benchmark: scent_routing.core (Slice A) is not present in "
              "this tree; refusing to write results without the real "
              "router. Re-run after Slice A merges.", file=sys.stderr)
        return 1

    try:
        results = run_benchmark(args.ticks, args.backends, seeds)
    except ValueError as exc:
        print(f"benchmark: invalid input: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"benchmark: {exc}", file=sys.stderr)
        return 1

    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=2)
        fh.write("\n")

    print(f"{'strategy':<20} {'mean_ms':>9} {'p95_ms':>9} {'jain':>6} "
          f"{'adapt_ticks':>11}  (mean over {len(seeds)} seeds)")
    for strategy in STRATEGIES:
        agg = results["strategies"][strategy]["aggregate"]
        adapt = agg["adaptation_ticks"]
        print(f"{strategy:<20} {agg['mean_latency_ms']:>9.2f} "
              f"{agg['p95_latency_ms']:>9.2f} {agg['jain_fairness']:>6.3f} "
              f"{('-' if adapt is None else round(adapt, 1)):>11}")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
