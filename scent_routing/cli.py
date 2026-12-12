"""Command-line interface for Scent Routing (Slice C).

Usage::

    scent demo  [--ticks N] [--seed S] [--backends B] [--no-shift]
    scent bench [--ticks N] [--seed S] [--backends B] [--no-shift]

``demo`` runs a short simulation of all three strategies and prints a
summary; ``bench`` runs the full-length comparison and prints the table
(the file-writing benchmark with sensitivity sweep is
``bench/benchmark.py``).

Exit codes: 0 success, 2 usage/invalid input, 1 runtime failure (for
example the scent strategy before Slice A's core has merged).
"""

from __future__ import annotations

import argparse
import sys

from .sim import STRATEGIES, run_simulation

_HEADER = (
    f"{'strategy':<20} {'requests':>8} {'mean_ms':>9} {'p95_ms':>9} "
    f"{'jain':>6} {'adapt_ticks':>11}  load_shares"
)


def _format_row(metrics: dict) -> str:
    adapt = metrics["adaptation_ticks"]
    shares = " ".join(f"{s:.3f}" for s in metrics["load_shares"])
    return (
        f"{metrics['strategy']:<20} {metrics['requests']:>8} "
        f"{metrics['mean_latency_ms']:>9.2f} "
        f"{metrics['p95_latency_ms']:>9.2f} "
        f"{metrics['jain_fairness']:>6.3f} "
        f"{('-' if adapt is None else adapt):>11}  {shares}"
    )


def _run_table(ticks: int, seed: int, backends: int, shift) -> list[dict]:
    return [
        run_simulation(strategy, ticks=ticks, backends=backends, seed=seed,
                       hotspot_shift_tick=shift)
        for strategy in STRATEGIES
    ]


def _add_common(parser: argparse.ArgumentParser, default_ticks: int) -> None:
    parser.add_argument("--ticks", type=int, default=default_ticks,
                        help=f"simulation length in ticks (default "
                             f"{default_ticks})")
    parser.add_argument("--seed", type=int, default=42,
                        help="workload/router seed (default 42)")
    parser.add_argument("--backends", type=int, default=6,
                        help="number of backends (default 6)")
    parser.add_argument("--no-shift", action="store_true",
                        help="disable the mid-run hotspot shift "
                             "(default: shift at ticks // 2)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scent",
        description="Ant-colony backend routing simulation. "
                    "Research example, not a production load balancer.")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="short simulation, summary table")
    _add_common(demo, default_ticks=1000)
    bench = sub.add_parser("bench", help="full-length strategy comparison")
    _add_common(bench, default_ticks=3000)
    return parser


def main(argv=None) -> int:
    """Entry point.  Returns 0/1/2; argparse itself exits 2 on bad usage."""
    args = build_parser().parse_args(argv)
    shift = None if args.no_shift else args.ticks // 2
    try:
        results = _run_table(args.ticks, args.seed, args.backends, shift)
    except ValueError as exc:
        print(f"scent: invalid input: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"scent: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # unexpected runtime failure
        print(f"scent: error: {exc}", file=sys.stderr)
        return 1

    if args.command == "demo":
        print("Scent Routing demo -- pheromone trails vs baselines "
              f"({args.ticks} ticks, {args.backends} backends, "
              f"seed {args.seed}"
              + (", no hotspot shift)" if shift is None
                 else f", hotspot shift at tick {shift})"))
    else:
        print(f"Scent Routing bench -- {args.ticks} ticks, "
              f"{args.backends} backends, seed {args.seed}"
              + (", no hotspot shift" if shift is None
                 else f", hotspot shift at tick {shift}"))
    print(_HEADER)
    for metrics in results:
        print(_format_row(metrics))
    if args.command == "demo":
        print("Simulation only: heterogeneous worker-slot backends, "
              "Poisson arrivals, speeds reverse at the shift. "
              "Not a production load balancer.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
