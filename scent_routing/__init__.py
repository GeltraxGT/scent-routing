"""Scent Routing: ant-colony backend routing (research example).

Requests leave pheromone trails on fast paths, trails evaporate, congestion
repels — load balancing emerges without a controller.  Not a production
load balancer.  See CONTRACT.md / SPEC.md for the design and exact formulae.
"""

from .core import Backend, ScentRouter

__all__ = ["Backend", "ScentRouter"]
