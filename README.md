# Scent Routing

Ant-colony backend routing: requests leave pheromone trails on fast paths,
trails evaporate, congestion repels — load balancing emerges without a
controller.

> **Research example / simulation.** Not a production load balancer. The
> numbers below are from a documented simulation workload, not real traffic.

**Live demo:** https://geltraxgt.github.io/scent-routing/ ·
**Spec:** [SPEC.md](SPEC.md) · **Contract:** [CONTRACT.md](CONTRACT.md)

![Demo](docs/screenshots/demo.png)
![Trails adapting after a hotspot shift](docs/screenshots/trails.gif)

## The idea

Classic load balancers decide centrally: round-robin ignores speed,
least-connections reacts only to current load. Ants solve a similar problem
with no controller at all — a trail that gets reinforced by success and
erased by time.

Scent Routing copies that:

- **Deposit.** A completed request strengthens its backend's trail by
  `deposit * 50 / max(latency_ms, 1)` — fast paths gain more scent.
- **Evaporation.** Every tick, trails decay by `(1 - evaporation)` toward a
  floor, so yesterday's fast backend stops attracting traffic on reputation
  alone.
- **Congestion repels.** Choice weight is `trail^alpha * desirability^beta`
  with `desirability = 1 / (1 + congestion_penalty * in_flight / capacity)` —
  a hot trail to a saturated backend still loses.
- **Exploration.** With probability `exploration` (default 5%) a request
  picks uniformly, so new or recovered backends get rediscovered.
- **Failure is repellent.** A failed request halves the trail.

No controller, no global state beyond the trail table each router keeps from
its own observations.

## Simulation benchmark

`python3 bench/benchmark.py` — 6 heterogeneous backends (geometric speed
ladder 2.0→0.6), worker-slot queueing, Poisson arrivals (2.2/tick), 3,000
ticks, and a **hotspot shift at tick 1,500** where the speed ladder reverses:
the fastest backends become the slowest. Mean over 5 seeds; identical
arrivals/noise across strategies (common random numbers). Full data:
[bench/results.json](bench/results.json).

| strategy | mean latency | p95 latency | Jain fairness* | adaptation ticks |
|---|---:|---:|---:|---:|
| **scent** | **47.2 ms** | **94.1 ms** | 0.944 | 186 |
| round-robin | 64.1 ms | 140.8 ms | 0.996 | 16 |
| least-connections | 52.0 ms | 105.4 ms | 0.987 | 0 |

\* Capacity-normalised: load proportional to capacity scores 1.0.

Honest reading: scent routing wins on latency (−26% mean vs round-robin,
−9% vs least-connections) because trails learn *which* backends are fast,
not just which are idle. It pays for that memory after the hotspot shift:
~186 ticks to re-converge while least-connections, having no memory, is
already at its steady state. Memory is the feature and the cost.

### Parameter sensitivity (seed 42) — part of the result

| evaporation | mean ms | adaptation ticks |
|---:|---:|---:|
| 0 (never forget) | 97.5 | 1,259 |
| 0.005 | 50.9 | 659 |
| 0.02 (default) | 46.2 | 203 |
| 0.05 | 45.1 | 32 |
| 0.10 | 44.9 | 12 |

| exploration | mean ms | adaptation ticks |
|---:|---:|---:|
| 0 | 51.2 | 982 |
| 0.02 | 46.3 | 122 |
| 0.05 (default) | 46.2 | 203 |
| 0.15 | 47.8 | 91 |

Turn evaporation off and the colony cannot forget the pre-shift world —
mean latency doubles. Defaults are reasonable, not optimal; faster
evaporation did better on this workload. Tuning is workload-dependent,
which is the honest headline.

## Quickstart

```bash
git clone https://github.com/GeltraxGT/scent-routing.git
cd scent-routing
./bin/scent demo     # short simulation summary
./bin/scent bench    # strategy comparison table
python3 -m unittest discover -s tests
```

```python
from scent_routing import Backend, ScentRouter

router = ScentRouter([
    Backend("api-1", base_latency_ms=12, capacity=2.0),
    Backend("api-2", base_latency_ms=40, capacity=1.0),
    Backend("api-3", base_latency_ms=90, capacity=0.6),
], seed=42)

backend = router.choose()
# ... send the request, measure it ...
router.record(backend, latency_ms=14.0, success=True)
router.tick()  # evaporation beat
```

Python 3.10+, standard library only.

## Layout

- `scent_routing/core.py` — trail table + `ScentRouter`
- `scent_routing/sim.py` — simulation, strategies, metrics
- `scent_routing/cli.py`, `bin/scent` — `demo|bench` CLI
- `SPEC.md` — RFC-style specification (not an IETF document)
- `web/` — self-contained demo (labelled in-browser simulation)
- `bench/` — benchmark harness + committed real results
- `tests/` — 72 unittest tests

## Honest limits

- Simulation only: worker-slot queueing and a synthetic hotspot shift, not
  measured production traffic. Latency wins are workload-shaped.
- Parameter sensitivity is real (tables above); there is no universal
  evaporation/exploration setting, and defaults are not claimed optimal.
- Trails can be poisoned: a backend that lies about latency, or sybil
  backends diluting exploration, are discussed in SPEC.md, not solved.
- Herding/oscillation is possible when many routers share stale trails;
  congestion desirability dampens but does not eliminate it.
- Single-router trail table; no gossip/federation between routers yet.

## Future work

Trail gossip between routers, adaptive evaporation (forget faster when
prediction error spikes), power-of-two-choices hybrid, real HTTP backend
pool demo, per-tenant scent namespaces.

MIT licensed. Part of the Crazy Concepts / connections series.
