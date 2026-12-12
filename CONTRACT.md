# Scent Routing — binding contract

Ant-colony backend routing: requests leave pheromone trails on fast paths,
trails evaporate, congestion repels, load balancing emerges without a
controller. Python stdlib only. GeltraxGT only.

## Package layout (binding)

- `scent_routing/__init__.py` — re-exports public API.
- `scent_routing/core.py` — trail table + router (Slice A).
- `scent_routing/sim.py` — simulation + strategies + metrics (Slice C).
- `scent_routing/cli.py` + `bin/scent` — `demo|bench`, exit 0/2/1 (Slice C).
- `SPEC.md` — RFC-style spec (Slice B).
- `web/index.html`, `web/scent.js`, `web/style.css` — demo (Slice B).
- `bench/benchmark.py`, `bench/results.json` — benchmark (Slice C, real run).
- `tests/test_*.py` — unittest, must pass on Python 3.10 and 3.12.
- `README.md`, `docs/screenshots/` — integration.

## Core API (binding, Slice A implements)

```python
@dataclass
class Backend:
    id: str
    base_latency_ms: float = 20.0
    capacity: float = 1.0        # relative speed/capacity weight

class ScentRouter:
    def __init__(self, backends, *, evaporation=0.02, deposit=1.0,
                 exploration=0.05, alpha=1.0, beta=1.0,
                 congestion_penalty=1.0, seed=42): ...
    def choose(self, exclude=()) -> str: ...          # backend id
    def probabilities(self, exclude=()) -> dict[str, float]: ...
    def record(self, backend_id, latency_ms, *, success=True) -> None: ...
    def tick(self, dt=1.0) -> None: ...               # evaporation
    def trails(self) -> dict[str, float]: ...
    def set_load(self, backend_id, in_flight: int) -> None: ...
```

Semantics:
- Trail starts at 1.0 per backend. `record` deposits
  `deposit * reference_latency / max(latency_ms, 1)` scaled so fast paths
  gain more; failures deposit nothing and multiply trail by 0.5 (repellent).
  Reference latency = median-ish constant 50 ms unless justified otherwise;
  document the exact formula in code + SPEC.
- `tick(dt)`: every trail *= (1 - evaporation) ** dt, floored at `min_trail`
  (default 0.01) so no path ever fully dies.
- Choice probability ∝ trail**alpha * desirability**beta where desirability
  falls with in-flight load: `1 / (1 + congestion_penalty * in_flight/capacity)`.
- With probability `exploration`, choose uniformly among eligible backends
  (exploration floor, so new/recovered backends get rediscovered).
- Deterministic given `seed` (own `random.Random` instance).
- Invalid inputs raise `ValueError` (unknown backend, negative latency,
  empty backend list, duplicate ids, parameters out of range).

## Simulation API (binding, Slice C implements)

```python
def run_simulation(strategy, *, ticks=3000, backends=6, seed=42,
                   hotspot_shift_tick=1500) -> dict
# strategy in {"scent", "round_robin", "least_connections"}
# returns metrics dict: strategy, requests, mean_latency_ms, p95_latency_ms,
#   load_shares (list), jain_fairness, adaptation_ticks (ticks after shift
#   until rolling mean latency within 10% of post-shift steady state, or None)
```

Workload: Poisson-ish arrivals per tick, each backend has base latency and
queueing: latency grows with in-flight/capacity. Hotspot shift: at
`hotspot_shift_tick` the fastest backends become slowest (speeds rotate),
so strategies must re-adapt. Same seed ⇒ identical workload across
strategies (common random numbers for arrivals/service noise where feasible;
document where not).

## Rules for all slices

- Stdlib only, no pip installs. No credentials read/printed/committed.
- Real PRs/issues, no backdating. PRs merge only after green CI.
- Push via `~/workspace/ci-healer-tools/api_push.py <clone> <branch> scent-routing`
  (plain git push never works for GeltraxGT). Identity:
  GeltraxGT <88043201+GeltraxGT@users.noreply.github.com>.
- API-push replay drops executable bit: restore `bin/scent` mode 100755 with a
  mode-only API commit if needed; verify remote tree mode.
- Honest limits everywhere: simulation, parameter sensitivity, not production.
