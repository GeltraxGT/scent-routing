"""Trail table and router for Scent Routing (Slice A, per CONTRACT.md).

Ant-colony backend routing: requests leave pheromone trails on fast paths,
trails evaporate, congestion repels, and load balancing emerges without a
controller.  This is a research example / simulation, not a production load
balancer.

Exact formulae (binding contract, documented here for SPEC.md)
---------------------------------------------------------------
* Every backend starts with trail ``1.0``.
* Successful ``record(backend, latency_ms)`` deposits pheromone::

      trail += deposit * reference_latency_ms / max(latency_ms, 1.0)

  with ``reference_latency_ms = 50.0`` by default.  A 50 ms response deposits
  exactly ``deposit``; a 10 ms response deposits ``5 * deposit``; a 500 ms
  response deposits ``0.1 * deposit``.  Fast paths therefore gain trail much
  faster than slow ones.  There is no upper cap on trail: evaporation (see
  ``tick``) is the counterweight, so callers that never tick will see trails
  grow without bound (relative probabilities still stay meaningful).
* Failed ``record(..., success=False)`` deposits nothing and applies a
  repellent: ``trail *= 0.5``, floored at ``min_trail`` so a path never
  fully dies and a recovered backend can be rediscovered.
* ``tick(dt)`` evaporates every trail::

      trail = max(min_trail, trail * (1 - evaporation) ** dt)

  with ``min_trail = 0.01`` by default.
* Choice weight for an eligible backend::

      weight = trail ** alpha * desirability ** beta
      desirability = 1 / (1 + congestion_penalty * in_flight / capacity)

  so congestion (in-flight requests relative to capacity) repels new work.
* Exploration floor: with probability ``exploration`` the router picks
  uniformly among eligible backends, ignoring trails and load.  Otherwise it
  picks with probability proportional to ``weight``.  ``probabilities()``
  returns exactly that mixture::

      p_i = exploration / n_eligible
            + (1 - exploration) * weight_i / sum(weight)

  so every eligible backend always has probability at least
  ``exploration / n_eligible`` (when ``exploration > 0``), which is what lets
  new or recovered backends get rediscovered.
* Determinism: all randomness comes from a private ``random.Random(seed)``
  instance; the same seed and the same sequence of calls give the same
  choices.  ``probabilities()``, ``trails()``, ``record()``, ``tick()`` and
  ``set_load()`` consume no randomness.

Invalid inputs raise ``ValueError``: empty backend list, duplicate or empty
backend ids, non-positive ``base_latency_ms``/``capacity``, unknown backend
ids (including in ``exclude``), negative or non-finite latency, negative
``dt``, negative ``in_flight``, excluding every backend, and parameters out
of range (``evaporation`` in [0, 1), ``exploration`` in [0, 1],
``deposit`` > 0, ``alpha``/``beta``/``congestion_penalty`` >= 0,
``min_trail`` > 0, ``reference_latency_ms`` > 0).

Stdlib only.  Python 3.10+.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Dict, Iterable, List, Tuple

__all__ = ["Backend", "ScentRouter"]

#: Multiplicative repellent applied to a backend's trail on failure.
FAILURE_FACTOR = 0.5

#: Trail every backend starts with.
INITIAL_TRAIL = 1.0


def _is_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


@dataclass
class Backend:
    """A routable backend.

    ``base_latency_ms`` is descriptive metadata for simulations/callers; the
    router itself learns from observed latencies passed to ``record``.
    ``capacity`` is a relative speed/capacity weight used to normalise the
    congestion (in-flight) penalty.
    """

    id: str
    base_latency_ms: float = 20.0
    capacity: float = 1.0

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("backend id must be a non-empty string")
        if not _is_finite_number(self.base_latency_ms) or self.base_latency_ms <= 0:
            raise ValueError("base_latency_ms must be a positive finite number")
        if not _is_finite_number(self.capacity) or self.capacity <= 0:
            raise ValueError("capacity must be a positive finite number")


class ScentRouter:
    """Pheromone-trail backend router.  See module docstring for formulae."""

    def __init__(
        self,
        backends: Iterable[Backend],
        *,
        evaporation: float = 0.02,
        deposit: float = 1.0,
        exploration: float = 0.05,
        alpha: float = 1.0,
        beta: float = 1.0,
        congestion_penalty: float = 1.0,
        seed: int = 42,
        min_trail: float = 0.01,
        reference_latency_ms: float = 50.0,
    ) -> None:
        backend_list = list(backends) if backends is not None else []
        if not backend_list:
            raise ValueError("at least one backend is required")
        for backend in backend_list:
            if not isinstance(backend, Backend):
                raise ValueError("backends must be Backend instances")
        ids = [b.id for b in backend_list]
        if len(set(ids)) != len(ids):
            raise ValueError("backend ids must be unique")

        if not _is_finite_number(evaporation) or not 0.0 <= evaporation < 1.0:
            raise ValueError("evaporation must be in [0, 1)")
        if not _is_finite_number(deposit) or deposit <= 0:
            raise ValueError("deposit must be a positive finite number")
        if not _is_finite_number(exploration) or not 0.0 <= exploration <= 1.0:
            raise ValueError("exploration must be in [0, 1]")
        if not _is_finite_number(alpha) or alpha < 0:
            raise ValueError("alpha must be a non-negative finite number")
        if not _is_finite_number(beta) or beta < 0:
            raise ValueError("beta must be a non-negative finite number")
        if not _is_finite_number(congestion_penalty) or congestion_penalty < 0:
            raise ValueError(
                "congestion_penalty must be a non-negative finite number"
            )
        if not _is_finite_number(min_trail) or min_trail <= 0:
            raise ValueError("min_trail must be a positive finite number")
        if (
            not _is_finite_number(reference_latency_ms)
            or reference_latency_ms <= 0
        ):
            raise ValueError(
                "reference_latency_ms must be a positive finite number"
            )

        self._backends: Dict[str, Backend] = {b.id: b for b in backend_list}
        self._order: Tuple[str, ...] = tuple(ids)
        self._trails: Dict[str, float] = {bid: INITIAL_TRAIL for bid in ids}
        self._in_flight: Dict[str, int] = {bid: 0 for bid in ids}

        self.evaporation = float(evaporation)
        self.deposit = float(deposit)
        self.exploration = float(exploration)
        self.alpha = float(alpha)
        self.beta = float(beta)
        self.congestion_penalty = float(congestion_penalty)
        self.min_trail = float(min_trail)
        self.reference_latency_ms = float(reference_latency_ms)
        self._rng = random.Random(seed)

    # -- introspection ----------------------------------------------------

    @property
    def backends(self) -> List[Backend]:
        """Backends in the order they were supplied (a copy of the list)."""
        return [self._backends[bid] for bid in self._order]

    def trails(self) -> Dict[str, float]:
        """Current pheromone trail per backend id (a copy)."""
        return {bid: self._trails[bid] for bid in self._order}

    def loads(self) -> Dict[str, int]:
        """Current in-flight count per backend id (a copy)."""
        return {bid: self._in_flight[bid] for bid in self._order}

    # -- routing ----------------------------------------------------------

    def _eligible(self, exclude: Iterable[str]) -> List[str]:
        excluded = set()
        for bid in exclude or ():
            if bid not in self._backends:
                raise ValueError("unknown backend in exclude: %r" % (bid,))
            excluded.add(bid)
        eligible = [bid for bid in self._order if bid not in excluded]
        if not eligible:
            raise ValueError("all backends are excluded")
        return eligible

    def _weight(self, backend_id: str) -> float:
        backend = self._backends[backend_id]
        desirability = 1.0 / (
            1.0
            + self.congestion_penalty
            * self._in_flight[backend_id]
            / backend.capacity
        )
        return (self._trails[backend_id] ** self.alpha) * (
            desirability ** self.beta
        )

    def probabilities(
        self, exclude: Iterable[str] = ()
    ) -> Dict[str, float]:
        """Exact choice distribution over eligible backends; sums to 1.

        Includes the exploration floor (see module docstring), so this is
        precisely the distribution ``choose`` samples from.
        """
        eligible = self._eligible(exclude)
        weights = {bid: self._weight(bid) for bid in eligible}
        total = sum(weights.values())
        n = len(eligible)
        floor = self.exploration / n
        if total <= 0.0:  # only if every weight underflowed to 0
            return {bid: 1.0 / n for bid in eligible}
        return {
            bid: floor + (1.0 - self.exploration) * weights[bid] / total
            for bid in eligible
        }

    def choose(self, exclude: Iterable[str] = ()) -> str:
        """Pick a backend id, honouring the exploration floor."""
        eligible = self._eligible(exclude)
        if self._rng.random() < self.exploration:
            return eligible[self._rng.randrange(len(eligible))]
        weights = [self._weight(bid) for bid in eligible]
        total = sum(weights)
        if total <= 0.0:
            return eligible[self._rng.randrange(len(eligible))]
        pick = self._rng.random() * total
        cumulative = 0.0
        for bid, weight in zip(eligible, weights):
            cumulative += weight
            if pick < cumulative:
                return bid
        return eligible[-1]  # floating-point guard

    # -- feedback ---------------------------------------------------------

    def _require(self, backend_id: str) -> None:
        if backend_id not in self._backends:
            raise ValueError("unknown backend: %r" % (backend_id,))

    def record(
        self, backend_id: str, latency_ms: float, *, success: bool = True
    ) -> None:
        """Deposit pheromone for a fast success; repel on failure.

        Success: ``trail += deposit * reference_latency_ms / max(latency, 1)``.
        Failure: ``trail = max(min_trail, trail * 0.5)``, latency is still
        validated but otherwise ignored.
        """
        self._require(backend_id)
        if not _is_finite_number(latency_ms) or latency_ms < 0:
            raise ValueError("latency_ms must be a non-negative finite number")
        if success:
            self._trails[backend_id] += (
                self.deposit
                * self.reference_latency_ms
                / max(float(latency_ms), 1.0)
            )
        else:
            self._trails[backend_id] = max(
                self.min_trail, self._trails[backend_id] * FAILURE_FACTOR
            )

    def tick(self, dt: float = 1.0) -> None:
        """Evaporate every trail: ``trail *= (1 - evaporation) ** dt``,
        floored at ``min_trail``."""
        if not _is_finite_number(dt) or dt < 0:
            raise ValueError("dt must be a non-negative finite number")
        factor = (1.0 - self.evaporation) ** float(dt)
        for bid in self._order:
            self._trails[bid] = max(self.min_trail, self._trails[bid] * factor)

    def set_load(self, backend_id: str, in_flight: int) -> None:
        """Set the in-flight request count used for congestion repulsion."""
        self._require(backend_id)
        if (
            not isinstance(in_flight, int)
            or isinstance(in_flight, bool)
            or in_flight < 0
        ):
            raise ValueError("in_flight must be a non-negative integer")
        self._in_flight[backend_id] = in_flight
