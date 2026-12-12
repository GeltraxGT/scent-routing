"""Simulation harness for Scent Routing (Slice C, per CONTRACT.md).

Compares three routing strategies over one shared, seeded workload:

- ``scent``             -- the pheromone router from ``scent_routing.core``
                           (Slice A).  Trails are the only learned state;
                           the simulator feeds it completions via
                           ``record()``, in-flight counts via ``set_load()``
                           and one evaporation ``tick()`` per simulated tick.
- ``round_robin``       -- cycles through backends in order, blind to speed
                           and load.
- ``least_connections`` -- picks the backend with the fewest in-flight
                           requests (ties broken by lowest index).  Raw
                           connection count, *not* capacity-weighted: that
                           is the classic algorithm, and weighting it would
                           hand it the capacity oracle the scent router only
                           gets through its congestion term.

Workload model (documented choices; this is a simulation, not production)
--------------------------------------------------------------------------
- Time is discrete: one tick = ``TICK_MS`` (10 ms).
- Backends form a fixed heterogeneous ladder: relative speeds are
  geometrically spaced from 2.0 down to 0.6 (for 6 backends), mean service
  time (``base_latency_ms``) is ``60 / speed`` ms and capacity equals
  speed.  The ladder is *not* seed-dependent, so a seed fully determines
  arrivals, service noise and router randomness.
- Arrivals per tick are Poisson(``arrival_rate``), mean 2.2/tick by
  default: roughly 46% of aggregate service capacity if load were spread
  proportionally to speed, but about 92% of the slowest backend's
  capacity under equal shares -- queueing matters, nothing collapses.
- Queueing is a worker-slot model, not a latency formula: each backend
  has ``WORKERS_PER_BACKEND`` parallel slots; a request starts at
  ``max(now, earliest slot-free time)``, runs for
  ``base_i * noise`` ms, and its latency is wait + service.  Latency
  therefore grows with in-flight-per-capacity emergently, while
  throughput stays constant under overload (a snapshot
  ``latency = base * (1 + f/capacity)`` model would instead make an
  overloaded backend's throughput *fall* and its queue explode
  super-linearly, which is not how servers behave).  ``noise`` is a
  mean-~1 lognormal multiplier (sigma 0.25, clipped to [0.4, 2.5]).
  A request counts as in flight until the tick boundary at or after its
  finish time.
- Hotspot shift: at ``hotspot_shift_tick`` the speed ladder is *reversed*
  -- the fastest backend becomes the slowest and vice versa (base
  latencies and capacities swap accordingly).  Strategies are not told.
  In particular the scent router keeps the ``Backend`` objects it was
  constructed with, so its congestion normalisation goes stale exactly
  like real instance metadata would; it must re-adapt through trails.
- Feedback: the scent router hears about a request only when it
  *completes* (``record`` at completion tick), not at assignment.

Common random numbers
---------------------
The workload (arrival counts per tick and the per-request noise
multiplier, indexed by global arrival sequence number) is pre-generated
from the seed *before* any strategy runs.  The same seed therefore gives
every strategy identical arrivals and identical per-request noise,
whichever backend each request lands on.  What cannot be shared is the
router's own exploration/choice randomness (only the scent strategy has
any) and the queueing state, which is precisely what differs.

Metrics
-------
``run_simulation`` returns exactly the contract keys.  Notes:

- ``load_shares`` is each backend's share of all requests over the whole
  run (sums to 1).  With a mid-run hotspot reversal, a strategy that
  adapts perfectly still shows near-uniform whole-run shares, because
  its pre- and post-shift shares mirror each other.
- ``jain_fairness`` is Jain's index over *capacity-normalised* shares,
  ``share_i / capacity_share_i``, using each backend's time-averaged
  capacity across the shift.  Plain Jain over raw shares would score
  round-robin a perfect 1.0 for sending equal traffic to unequal
  backends; normalising asks the meaningful question -- is load
  proportional to capacity?
- ``p95_latency_ms`` uses the nearest-rank method.
- ``adaptation_ticks``: let steady state be the mean latency of requests
  assigned in the final 20% of ticks.  Using forward windows of
  ``W = min(100, ...)`` ticks, it is the first tick ``t >= shift`` whose
  window mean is within 10% of steady state *and stays* within 10% for
  the next ``W`` window positions (sustained, not a lucky crossing),
  reported as ``t - shift``.  ``None`` when there is no shift or the
  criterion is never met.  Note this measures convergence to each
  strategy's *own* post-shift steady state: round-robin's aggregate
  latency barely moves when speeds permute under equal shares, so it
  "adapts" instantly while staying slow; read it next to mean latency.
"""

from __future__ import annotations

import heapq
import math
import random

try:  # Slice A core; absent until that slice merges.
    from .core import Backend, ScentRouter
except ModuleNotFoundError as _exc:  # pragma: no cover - pre-merge path
    if _exc.name not in ("scent_routing.core", "core"):
        raise
    Backend = None  # type: ignore[assignment]
    ScentRouter = None  # type: ignore[assignment]

STRATEGIES = ("scent", "round_robin", "least_connections")

TICK_MS = 10.0
DEFAULT_ARRIVAL_RATE = 2.2  # mean arrivals per tick
WORKERS_PER_BACKEND = 4  # parallel service slots per backend
_FASTEST_SPEED = 2.0
_SLOWEST_SPEED = 0.6
_BASE_LATENCY_AT_SPEED_1 = 60.0  # ms; base_i = 60 / speed_i


def core_available() -> bool:
    """True when Slice A's ``scent_routing.core`` is importable."""
    return ScentRouter is not None


def _backend_profiles(count: int) -> list[tuple[float, float]]:
    """(base_latency_ms, capacity) per backend, fastest first."""
    if count == 1:
        speeds = [1.0]
    else:
        lo, hi = math.log(_SLOWEST_SPEED), math.log(_FASTEST_SPEED)
        speeds = [
            math.exp(hi + (lo - hi) * i / (count - 1)) for i in range(count)
        ]
    return [(_BASE_LATENCY_AT_SPEED_1 / s, s) for s in speeds]


def _poisson(rng: random.Random, lam: float) -> int:
    """Knuth's algorithm; fine for the small rates used here."""
    limit = math.exp(-lam)
    k, p = 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _workload(ticks: int, seed: int, arrival_rate: float):
    """Pre-generate (arrivals per tick, per-request noise) from the seed.

    Separate RNG streams for arrivals and noise so neither depends on
    strategy behaviour: this is the common-random-numbers mechanism.
    """
    arrival_rng = random.Random(seed ^ 0x5CEA71)
    noise_rng = random.Random(seed ^ 0x5CEA72)
    arrivals = [_poisson(arrival_rng, arrival_rate) for _ in range(ticks)]
    noises = []
    for _ in range(sum(arrivals)):
        noise = math.exp(noise_rng.gauss(-0.03125, 0.25))  # mean ~1
        noises.append(min(2.5, max(0.4, noise)))
    return arrivals, noises


def _jain(values: list[float]) -> float:
    n = len(values)
    if n <= 1:
        return 1.0
    total = sum(values)
    squares = sum(v * v for v in values)
    if squares == 0.0:
        return 1.0
    return (total * total) / (n * squares)


def _adaptation_ticks(per_tick_sum, per_tick_count, ticks, shift):
    if shift is None:
        return None
    steady_ticks = max(1, ticks // 5)
    steady_sum = sum(per_tick_sum[ticks - steady_ticks:])
    steady_count = sum(per_tick_count[ticks - steady_ticks:])
    if steady_count == 0:
        return None
    steady = steady_sum / steady_count
    post = ticks - shift
    window = min(100, max(1, post // 4))
    # Prefix sums for forward-window means.
    prefix_sum = [0.0]
    prefix_count = [0]
    for s, c in zip(per_tick_sum, per_tick_count):
        prefix_sum.append(prefix_sum[-1] + s)
        prefix_count.append(prefix_count[-1] + c)

    def window_ok(t: int) -> bool:
        count = prefix_count[t + window] - prefix_count[t]
        if count == 0:
            return False
        mean = (prefix_sum[t + window] - prefix_sum[t]) / count
        return abs(mean - steady) <= 0.10 * steady

    last_start = ticks - window
    confirm = min(window, max(0, last_start - shift))
    for t in range(shift, last_start + 1):
        span = min(confirm, last_start - t)
        if all(window_ok(t + k) for k in range(span + 1)):
            # Require the full confirmation span unless the run ends.
            if span == confirm or t + span >= last_start:
                return t - shift
    return None


def _validate(strategy, ticks, backends, seed, hotspot_shift_tick,
              arrival_rate):
    if strategy not in STRATEGIES:
        raise ValueError(
            f"unknown strategy {strategy!r}; expected one of {STRATEGIES}"
        )
    for name, value in (("ticks", ticks), ("backends", backends),
                        ("seed", seed)):
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"{name} must be an int, got {value!r}")
    if ticks < 1:
        raise ValueError(f"ticks must be >= 1, got {ticks}")
    if backends < 1:
        raise ValueError(f"backends must be >= 1, got {backends}")
    if hotspot_shift_tick is not None:
        if (not isinstance(hotspot_shift_tick, int)
                or isinstance(hotspot_shift_tick, bool)
                or not 0 <= hotspot_shift_tick < ticks):
            raise ValueError(
                "hotspot_shift_tick must be None or an int in "
                f"[0, ticks), got {hotspot_shift_tick!r}"
            )
    if arrival_rate is not None and not arrival_rate > 0:
        raise ValueError(f"arrival_rate must be > 0, got {arrival_rate!r}")


def run_simulation(strategy, *, ticks=3000, backends=6, seed=42,
                   hotspot_shift_tick=1500, arrival_rate=None,
                   evaporation=0.02, deposit=1.0, exploration=0.05,
                   alpha=1.0, beta=1.0, congestion_penalty=1.0) -> dict:
    """Run one strategy over the seeded workload; return contract metrics.

    The router-parameter keywords (``evaporation`` ... ``congestion_penalty``)
    only affect the ``scent`` strategy and exist for the benchmark's
    sensitivity sweep; defaults match the contract's ``ScentRouter``
    defaults.  ``arrival_rate`` overrides the mean arrivals per tick.

    Raises ``ValueError`` for invalid inputs and ``RuntimeError`` if the
    scent strategy is requested before Slice A's core has merged.
    """
    _validate(strategy, ticks, backends, seed, hotspot_shift_tick,
              arrival_rate)
    if arrival_rate is None:
        arrival_rate = DEFAULT_ARRIVAL_RATE

    profiles = _backend_profiles(backends)  # pre-shift, fastest first
    ids = [f"backend-{i}" for i in range(backends)]

    router = None
    if strategy == "scent":
        if not core_available():
            raise RuntimeError(
                "scent strategy requires scent_routing.core (Slice A), "
                "which is not present in this tree yet"
            )
        router = ScentRouter(
            [Backend(id=ids[i], base_latency_ms=profiles[i][0],
                     capacity=profiles[i][1]) for i in range(backends)],
            evaporation=evaporation, deposit=deposit,
            exploration=exploration, alpha=alpha, beta=beta,
            congestion_penalty=congestion_penalty, seed=seed,
        )

    arrivals, noises = _workload(ticks, seed, arrival_rate)
    current = list(profiles)  # swapped (reversed) at the hotspot shift
    # Earliest-free time (ms) of each worker slot, per backend.
    slots = [[0.0] * WORKERS_PER_BACKEND for _ in range(backends)]
    for heap in slots:
        heapq.heapify(heap)
    in_flight = [0] * backends
    assigned = [0] * backends
    latencies: list[float] = []
    per_tick_sum = [0.0] * ticks
    per_tick_count = [0] * ticks
    completions: list[tuple[int, int, int, float]] = []  # heap by tick
    rr_pointer = 0
    index_of = {bid: i for i, bid in enumerate(ids)}
    seq = 0

    for tick in range(ticks):
        # Completions first: free capacity, deliver scent feedback.
        while completions and completions[0][0] <= tick:
            _, _, idx, latency = heapq.heappop(completions)
            in_flight[idx] -= 1
            if router is not None:
                router.record(ids[idx], latency)
        if tick == hotspot_shift_tick:
            current = list(reversed(profiles))
        if router is not None:
            router.tick(1.0)
            for i in range(backends):
                router.set_load(ids[i], in_flight[i])

        for _ in range(arrivals[tick]):
            if strategy == "scent":
                idx = index_of[router.choose()]
            elif strategy == "round_robin":
                idx = rr_pointer % backends
                rr_pointer += 1
            else:  # least_connections, raw count, lowest-index ties
                idx = min(range(backends), key=lambda i: (in_flight[i], i))

            base, _capacity = current[idx]
            now_ms = tick * TICK_MS
            start_ms = max(now_ms, heapq.heappop(slots[idx]))
            finish_ms = start_ms + base * noises[seq]
            heapq.heappush(slots[idx], finish_ms)
            latency = finish_ms - now_ms
            seq += 1
            duration = max(1, math.ceil(latency / TICK_MS))
            heapq.heappush(completions, (tick + duration, seq, idx, latency))
            in_flight[idx] += 1
            assigned[idx] += 1
            latencies.append(latency)
            per_tick_sum[tick] += latency
            per_tick_count[tick] += 1
            if router is not None:
                router.set_load(ids[idx], in_flight[idx])

    requests = len(latencies)
    if requests == 0:  # only possible with a vanishing arrival rate
        return {
            "strategy": strategy,
            "requests": 0,
            "mean_latency_ms": 0.0,
            "p95_latency_ms": 0.0,
            "load_shares": [0.0] * backends,
            "jain_fairness": 1.0,
            "adaptation_ticks": None,
        }

    ordered = sorted(latencies)
    p95 = ordered[max(0, math.ceil(0.95 * requests) - 1)]
    load_shares = [count / requests for count in assigned]

    # Time-averaged capacity per backend across the hotspot reversal.
    if hotspot_shift_tick is None:
        avg_capacity = [profiles[i][1] for i in range(backends)]
    else:
        pre, post = hotspot_shift_tick, ticks - hotspot_shift_tick
        avg_capacity = [
            (pre * profiles[i][1]
             + post * profiles[backends - 1 - i][1]) / ticks
            for i in range(backends)
        ]
    total_capacity = sum(avg_capacity)
    normalised = [
        load_shares[i] / (avg_capacity[i] / total_capacity)
        for i in range(backends)
    ]

    return {
        "strategy": strategy,
        "requests": requests,
        "mean_latency_ms": sum(latencies) / requests,
        "p95_latency_ms": p95,
        "load_shares": load_shares,
        "jain_fairness": _jain(normalised),
        "adaptation_ticks": _adaptation_ticks(
            per_tick_sum, per_tick_count, ticks, hotspot_shift_tick),
    }
