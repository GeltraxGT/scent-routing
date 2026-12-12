# Scent Routing — Specification

```
Status:       Experimental / research example
Date:         2026-12-12
Category:     Informational (in spirit only — see below)
```

> **This is not an IETF document.** It is not an RFC, has not been reviewed
> by the IETF, IRTF, or any standards body, and carries no standards status
> whatsoever. It borrows the *style* of an RFC (numbered sections, normative
> keywords, a security-considerations section) because that style forces
> precision about behaviour and failure modes. Nothing here should be cited
> as a standard.

> **Honest scope up front:** Scent Routing is a simulation and teaching
> model of ant-colony-inspired load balancing. It is **not a production
> load balancer**, makes no production claim, and has not been evaluated
> against real traffic, real failure modes, or real adversarial load. Every
> quantitative statement in this document is about the model defined here,
> under the parameters stated, and is parameter-sensitive (Section 9).

The keywords **MUST**, **MUST NOT**, **SHOULD**, and **MAY** below describe
conformance to *this document's model* (so that the Python implementation,
the simulation, and the browser demo can be checked against one another),
not conformance to any external standard.

---

## 1. Introduction

Classical load-balancing strategies divide roughly into:

- **Stateless / cyclic** strategies (round-robin, weighted round-robin):
  simple, predictable, blind to actual backend health or speed.
- **Stateful greedy** strategies (least-connections, least-request,
  power-of-two-choices): react to current load, but typically not to
  *observed latency history*, and can herd (Section 11).
- **Latency-aware** strategies (e.g. EWMA-based pickers in the style of
  Finagle's aperture / peak-EWMA): react to measured latency, usually with
  a decaying average per backend.

Scent Routing explores a fourth framing borrowed from ant colony
optimisation (ACO): each backend path carries a scalar **pheromone trail**.
Completed requests *deposit* pheromone in inverse proportion to their
latency, trails *evaporate* continuously, current congestion *repels*
new requests, and a small uniform **exploration** floor guarantees every
backend keeps being probed. Routing is then a randomised choice weighted
by trail strength and congestion desirability. There is no controller, no
global optimisation step, and no explicit "pick the best backend" rule —
load distribution is an emergent steady state of deposit, evaporation,
and congestion feedback.

The point of the exercise is to study that emergence — especially
adaptation after the backend speed ranking inverts (a *hotspot shift*) —
not to claim superiority over the strategies above. Section 12 compares
them honestly, including where scent routing is worse.

## 2. Terminology

- **Backend**: a destination that can serve a request. Identified by a
  unique string `id`, with a `base_latency_ms` (unloaded service latency)
  and a `capacity` (relative speed/capacity weight; higher is more).
- **Trail** `τ_i`: non-negative scalar pheromone level for backend *i*.
  Higher trail ⇒ higher selection probability, all else equal.
- **In-flight** `n_i`: requests currently dispatched to backend *i* and
  not yet completed, as last reported to the router.
- **Desirability** `η_i`: congestion term that falls as `n_i` grows.
- **Deposit**: pheromone added to a trail when a request completes.
- **Evaporation**: multiplicative decay of all trails over time.
- **Repellent**: the trail penalty applied on a failed request.
- **Exploration**: uniform-random choice taken with fixed probability,
  ignoring trails.
- **Tick**: one unit of model time. Evaporation is applied per tick; the
  mapping from ticks to wall-clock seconds is a deployment choice this
  specification deliberately does not fix (see Section 9.3).
- **Hotspot shift**: an abrupt change in which backends are fast and which
  are slow (in the simulation, the speed ranking rotates/inverts).

## 3. Model overview

The router holds, per backend: a trail `τ_i` (initialised to 1.0) and a
last-reported in-flight count `n_i` (initialised to 0). It exposes four
operations:

| Operation | Effect |
|---|---|
| `choose(exclude=())` | Return one eligible backend id, sampled per Section 7. |
| `probabilities(exclude=())` | Return the normalised choice distribution (before exploration mixing is *not* assumed — see 7.3). |
| `record(backend_id, latency_ms, success=True)` | Deposit pheromone (success) or apply repellent (failure), per Sections 5 and 8. |
| `tick(dt=1.0)` | Evaporate all trails per Section 6. |
| `set_load(backend_id, in_flight)` | Update the congestion input `n_i`. |
| `trails()` | Return a snapshot of `{id: τ_i}` for observation. |

The caller owns dispatch, timing, and completion detection. The router
never blocks, never retries, and never observes anything except what is
reported through `record` and `set_load`. That narrow interface is the
whole design: all "intelligence" is in how deposits, evaporation, and
congestion shape the sampling distribution.

## 4. Parameters

| Parameter | Symbol | Default | Valid range | Meaning |
|---|---|---|---|---|
| `evaporation` | ρ | 0.02 | [0, 1) | Fraction of trail lost per tick. |
| `deposit` | D | 1.0 | > 0 | Overall deposit scale. |
| `exploration` | ε | 0.05 | [0, 1] | Probability of uniform-random choice. |
| `alpha` | α | 1.0 | ≥ 0 | Exponent on trail in the choice weight. |
| `beta` | β | 1.0 | ≥ 0 | Exponent on desirability in the choice weight. |
| `congestion_penalty` | κ | 1.0 | ≥ 0 | Strength of congestion repulsion. |
| `reference_latency_ms` | L_ref | 50 | > 0 | Latency at which a success deposits exactly `D`. |
| `min_trail` | τ_min | 0.01 | > 0 | Trail floor; no path ever fully dies. |
| `seed` | — | 42 | any int | Seed for the router's private RNG. |

Implementations MUST reject, with `ValueError`: an empty backend list,
duplicate backend ids, unknown backend ids in any operation, negative
latency, negative in-flight counts, and parameter values outside the
ranges above. (Failing loudly beats silently routing on garbage state.)

Determinism: given the same seed and the same sequence of calls, an
implementation MUST produce the same sequence of choices. Each router
owns a private `random.Random` instance; it MUST NOT consume or reseed
global RNG state, because simulations compare strategies under common
random numbers and shared RNG state would silently couple them.

## 5. Trail deposit

On a successful completion with observed latency `L` milliseconds:

```
Δτ = D · L_ref / max(L, 1)
τ_i ← τ_i + Δτ
```

With the defaults (D = 1, L_ref = 50 ms):

| Latency | Deposit |
|---|---|
| 5 ms | 10.0 |
| 10 ms | 5.0 |
| 25 ms | 2.0 |
| 50 ms | 1.0 |
| 100 ms | 0.5 |
| 500 ms | 0.1 |

Design notes:

- The deposit is **inverse in latency**, not e.g. `exp(-L)`: it is
  scale-free (doubling every latency halves every deposit, preserving
  ratios), easy to reason about, and matches classical ACO deposit rules
  (`Q / cost`). The cost of that simplicity is a long tail: extremely
  fast completions deposit very large amounts. The `max(L, 1)` clamp
  bounds a single deposit at `D · L_ref` (= 50 by default), which is
  still large relative to the initial trail of 1.0 — see the sensitivity
  discussion in Section 9.2 and the abuse discussion in Section 11.1.
- Deposits are **additive and unbounded above**. There is no trail
  ceiling in this model. A backend that is consistently fast accumulates
  a large trail, and only evaporation (Section 6) brings it back down.
  This asymmetry — fast to gain, slow to lose — is the central dynamical
  fact of the system and drives both its stability and its adaptation lag.
- `L_ref = 50 ms` is a normalisation constant, not a claim about typical
  latency. It sets the deposit magnitude relative to the initial trail
  (1.0) and the evaporation rate, and therefore *does* affect dynamics
  (Section 9.2); it is not a free cosmetic choice.

## 6. Evaporation

On `tick(dt)` (dt in ticks, default 1.0, MUST be ≥ 0):

```
τ_i ← max(τ_min, τ_i · (1 − ρ)^dt)      for every backend i
```

- Evaporation is **multiplicative**: all trails decay by the same
  *fraction*, so evaporation alone never changes the *ranking* or the
  *ratios* of trails — it only shrinks absolute magnitudes toward the
  floor, which progressively reduces the influence of old deposits
  relative to new ones. Forgetting is therefore relative, not absolute:
  a trail built long ago matters less only because newer deposits are
  comparatively larger, not because the old trail was erased.
- The **half-life** of a trail is `ln(0.5) / ln(1 − ρ)` ticks: ≈ 34 ticks
  at the default ρ = 0.02, ≈ 7 ticks at ρ = 0.1, ≈ 138 ticks at
  ρ = 0.005. This half-life is the model's memory horizon and the single
  most important parameter for adaptation speed (Section 10).
- The floor `τ_min = 0.01` guarantees every backend retains a non-zero
  choice weight even after arbitrarily long neglect, so recovery is
  always *possible* through the weighted path as well as through
  exploration. In practice the floor is so far below typical operating
  trails that exploration (Section 7.2) is the real rediscovery mechanism.

## 7. Choice rule

### 7.1 Congestion desirability

```
η_i = 1 / (1 + κ · n_i / capacity_i)
```

Desirability is 1.0 at zero load and falls hyperbolically. With κ = 1
and capacity 1: `n = 1 ⇒ η = 0.50`, `n = 3 ⇒ η = 0.25`,
`n = 9 ⇒ η = 0.10`. Dividing by capacity means a backend with twice the
capacity tolerates twice the in-flight count at the same desirability —
congestion is measured relative to what the backend can absorb.

This term is the negative feedback that prevents the positive feedback of
deposits from collapsing all traffic onto one backend: as the favoured
backend fills up, its desirability falls, diverting marginal requests to
less-loaded backends even while its trail remains highest. Remove it
(κ = 0) and the model degenerates toward winner-take-all with oscillation
(Section 11.3).

### 7.2 Weighted choice with exploration floor

For the eligible set E (all backends minus `exclude`; MUST be non-empty):

```
w_i = τ_i^α · η_i^β
P_weighted(i) = w_i / Σ_{j∈E} w_j

P(i) = ε / |E|  +  (1 − ε) · P_weighted(i)
```

Operationally: with probability ε, choose uniformly from E; otherwise
sample from `P_weighted`. α controls how sharply trail differences are
amplified (α > 1 is greedy, α < 1 flattens); β does the same for
congestion. Defaults α = β = 1 keep both influences linear and
interpretable.

The exploration floor ε = 0.05 is load-bearing, not decorative:

- A newly added or recovered backend starts at τ = 1.0 against incumbents
  that may hold trails in the tens or hundreds. Without exploration it
  would receive a negligible share and could take arbitrarily long to
  prove itself. With ε = 0.05 over 6 backends, every backend receives
  ≈ 0.83% of traffic unconditionally — enough to deposit fresh evidence.
- Exploration is also the sensor network for change: after a hotspot
  shift, it is exploratory requests to the newly-fast backends that first
  deposit the large amounts that start moving the distribution
  (Section 10).

The price is a permanent tax: ε of traffic is routed blindly, including
to known-slow or known-failing backends. ε trades steady-state optimality
for adaptability; there is no universally right value (Section 9).

### 7.3 `probabilities()`

`probabilities()` MUST return the full mixed distribution `P(i)` above
(including the exploration component), normalised to sum to 1 over the
eligible set, so that callers and tests observe the true sampling
distribution rather than the weighted component alone.

## 8. Failure repellent

On a failed request (`success=False`):

```
τ_i ← max(τ_min, 0.5 · τ_i)
```

No deposit is made, and the reported latency (if any) is ignored for
deposit purposes. The halving is deliberately stronger than a typical
deposit: at operating trails of, say, 20, one failure removes 10 units —
the equivalent of roughly five 25 ms successes. Rationale: failures
(timeouts, connection refusals, 5xx) usually signal a qualitatively
different condition than slowness, and routing should back off fast.

Consequences and caveats:

- Repeated failures drive a trail to the floor geometrically (halving each
  time), after which only exploration traffic probes the backend. If it
  recovers, exploratory successes rebuild the trail from the floor —
  slowly at first, because deposits must compete with incumbents' large
  trails (Section 10.2).
- The repellent is **indiscriminate**: a failure caused by the request
  itself (bad input, client disconnect) punishes the backend exactly like
  a backend fault. Callers SHOULD only report `success=False` for
  failures plausibly attributable to the backend. The model has no way to
  distinguish; this is a caller-responsibility boundary.
- A flapping backend (alternating success/failure) can hold a mid-level
  trail indefinitely and keep receiving weighted traffic. The model has
  no circuit breaker; Section 13 lists this as a known limit.

## 9. Parameter sensitivity

This model is **parameter-sensitive**, and pretending otherwise would be
dishonest. The defaults are a reasonable operating point for the bundled
simulation, not a tuned optimum for anything real.

### 9.1 Evaporation ρ vs. deposit scale D

What matters dynamically is the *balance* between deposit inflow and
evaporative outflow. In steady state a backend receiving share `s` of `R`
requests per tick at mean deposit `Δτ̄` equilibrates around
`τ* ≈ s · R · Δτ̄ / ρ` (for small ρ). Doubling D and doubling ρ leaves
τ* unchanged but halves the memory horizon — same steady state, faster
adaptation, noisier distribution. Conversely, low ρ with high D gives
huge, sluggish trails: stable in steady state, slow to notice change.
Any tuning discussion that treats ρ or D in isolation is meaningless;
the pair (and the request rate R, which the router does not control)
jointly set the dynamics. **This coupling to request rate is a real
weakness**: the same parameters behave differently at 10 req/tick and
10,000 req/tick, because deposits scale with traffic while evaporation
scales with ticks. A production design would normalise deposits by rate
or evaporate per-request; this model does neither, deliberately, to keep
the mechanism legible — but the limitation must be stated.

### 9.2 Deposit shape

Inverse-latency deposits reward the fastest backend superlinearly in
share terms: a backend twice as fast deposits twice as much *per
request*, and if it also receives twice the requests, its trail grows
four times as fast — positive feedback compounding. α > 1 amplifies this
further and can produce near-total capture by one backend (until
congestion repulsion balances it); α < 1 damps it toward fairness at the
cost of latency optimality. The clamp `max(L, 1)` and the choice of
L_ref bound single-deposit magnitude, but a backend reporting
suspiciously tiny latencies still dominates quickly (Section 11.1).

### 9.3 Tick semantics

Evaporation happens when the caller calls `tick()`. If ticks are
wall-clock seconds, ρ = 0.02 gives a ~34-second memory. If ticks are
"per 100 requests", the memory is ~3,400 requests. The model is
indifferent; the *behaviour* is not. Callers MUST pick a tick cadence
and understand ρ relative to it. The simulation and demo use one tick
per simulation step / animation beat.

### 9.4 Exploration ε and congestion κ

- ε too small ⇒ slow rediscovery, stale lock-in after shifts.
  ε too large ⇒ permanent blind-routing tax, floor under mean latency.
- κ too small ⇒ herding onto the trail leader, queueing blow-up there.
  κ too large ⇒ the router becomes least-connections with extra steps
  and trail information is wasted; also, `n_i` is only as fresh as the
  caller's `set_load` reports, so aggressive κ amplifies stale-load
  errors.

### 9.5 Summary table (directional, not measured optima)

| Change | Steady state | Adaptation | Risk |
|---|---|---|---|
| ρ ↑ | Noisier shares | Faster | Forgetting good paths; oscillation |
| D ↑ (ρ fixed) | Larger trails, sharper lock-in | Slower (relative) | Winner-take-all |
| α ↑ | More greedy | Faster capture, slower release | Capture + herding |
| β / κ ↑ | Load-spreading | Faster congestion relief | Stale-load sensitivity |
| ε ↑ | Worse mean latency floor | Faster rediscovery | Blind traffic to bad backends |

## 10. Adaptation behaviour

### 10.1 Hotspot shift

Consider the simulation's shift: at a known tick the fastest backends
become the slowest (speeds rotate). Expected qualitative behaviour:

1. **Immediately after the shift**, trails still favour the formerly-fast
   backends, so most weighted traffic goes to now-slow backends. Mean
   latency spikes. This is unavoidable for any history-based strategy;
   the question is recovery time.
2. **Congestion repulsion reacts first** (it depends on current
   in-flight, not history): as queues build on the now-slow leaders,
   η falls and marginal traffic spills to less-loaded backends.
3. **Deposits correct the trails**: slow completions deposit little
   (0.1–0.5), while exploratory and spilled requests to newly-fast
   backends deposit a lot (2–10). Combined with evaporation shrinking
   the old leaders' trails at ρ per tick, the distribution migrates.
4. **New steady state** resembles the old one with shares permuted,
   reached on a timescale of a few trail half-lives (≈ 34 ticks each at
   default ρ), modulated by request rate (Section 9.1).

The simulation quantifies this as `adaptation_ticks`: ticks after the
shift until the rolling mean latency returns within 10% of the post-shift
steady state (or `None` if it never does within the run). That metric —
not a vibe — is how adaptation claims about this model should be made.

### 10.2 Cold start and recovery

All trails start at 1.0, so initial routing is uniform-plus-exploration
until deposits differentiate backends; differentiation is fast because
early deposits (up to 50) dwarf the initial trail. A recovered backend
re-entering at the floor against large incumbent trails is the slow case:
exploration gives it ~ε/|E| of traffic, each success deposits, and its
share grows roughly exponentially once its weighted probability becomes
comparable to the exploration floor — but the initial climb from τ_min
can take many ticks if incumbents' trails are huge (low ρ, high traffic).
Operators of a real system would warm-start such a backend; the model
has no warm-start operation, by design simplicity, and Section 13 owns
that limit.

### 10.3 Steady state

In steady state, shares settle where marginal deposit inflow balances
evaporation and congestion repulsion balances trail attraction. Shares are
**not** proportional to speed or capacity in any exact sense, and the
model does not claim they are; the equilibrium is whatever the feedback
loops produce. Fairness (e.g. Jain's index over load shares, reported by
the simulation) is an *observed outcome*, not an objective the router
optimises.

## 11. Security and abuse considerations

Scent routing trusts its inputs completely. In any setting where backends
or callers are not fully trusted, that trust is attackable. (In this
repository everything is a local simulation, so these are design
considerations, not live vulnerabilities — but a spec that omits them
would be teaching the wrong lesson.)

### 11.1 Trail poisoning by lying backends

- **Fast liar**: a backend (or a compromised/misreporting caller) that
  reports artificially tiny latencies deposits up to `D · L_ref` per
  request and captures a dominant share within a few dozen requests.
  The clamp bounds per-request damage but not cumulative capture. There
  is no plausibility check, no per-backend deposit rate limit, and no
  cross-validation against independently measured latency. Mitigations a
  real design would need: measure latency at the router (never trust
  backend-reported timing), cap deposits relative to the current trail
  distribution, or use a bounded deposit function (e.g. `D · L_ref /
  (L_ref + L)`, which saturates). This model implements none of these;
  it documents the hole.
- **Slow liar / griefing**: reporting inflated latencies (or forced
  failures) for a *victim* backend drains its trail via tiny deposits
  and repellent halving, steering traffic away — e.g. onto
  attacker-controlled backends. Failure reports are the sharpest tool:
  each one halves the victim's trail, so ~10 forged failures erase a
  trail of 100. Any deployment MUST authenticate who may call `record`
  and attribute failures carefully (Section 8).
- **Sybil backends**: if backend registration is open, an attacker adds
  many identities; each starts at τ = 1.0 and receives exploration share
  ε/|E|, so aggregate attacker share grows with identity count while
  diluting everyone else's exploration. The model assumes a fixed,
  operator-controlled backend set.

### 11.2 Thundering herd

Because choice is randomised per request, scent routing herds less than a
deterministic "pick argmax" rule — but it can still herd in aggregate:
if many independent router instances share stale trail state (or one
router's distribution becomes very sharp, α large / trails very unequal),
a large fraction of traffic lands on one backend simultaneously, its
queue explodes, latency spikes, deposits collapse, and the herd stampedes
to the next backend. Congestion repulsion only helps if `n_i` is fresh;
with delayed load reports the herd arrives before the repulsion does.
Randomisation spreads the herd; it does not eliminate correlated
behaviour. This is the same failure family as least-connections herding
under stale state, softened but not solved.

### 11.3 Oscillation

Positive feedback (deposits) + negative feedback (congestion,
evaporation) + delay (requests in flight complete later, depositing
based on old conditions) is a classic recipe for oscillation: backend A
fills, repels, drains, attracts, fills… Oscillation amplitude grows with
α, D, and reporting delay, and shrinks with ρ and κ. The defaults are
chosen to be visibly stable in the bundled simulation, but stability is
a property of the parameter regime and workload, not of the algorithm in
general. Anyone adapting this model MUST test for oscillation under
their own load shape, especially bursty arrivals.

### 11.4 Information disclosure

Trails leak relative backend performance to anyone who can observe
routing shares. In multi-tenant settings that may reveal other tenants'
load patterns. Out of scope for a simulation; noted for completeness.

## 12. Comparison with other strategies

| Property | Round-robin | Least-connections | Power-of-two-choices | Scent routing |
|---|---|---|---|---|
| State | Counter only | In-flight counts | In-flight counts | Trails + in-flight |
| Uses latency history | No | No | No (classic form) | Yes, via deposits |
| Adapts to speed differences | No (equal shares) | Indirectly (fast drains sooner) | Indirectly | Directly |
| Adapts after hotspot shift | Nothing to adapt; shares unchanged, latency just worsens | Quickly, via queue lengths | Quickly | Over a few trail half-lives; spike first |
| Herding risk | None | High under stale counts | Low by construction | Moderate; randomisation helps |
| Fairness of shares | Perfectly equal | Load-equalising | Near load-equalising | Emergent, not guaranteed |
| Failure handling | None | None inherent | None inherent | Repellent halving + exploration probing |
| Parameter sensitivity | None | Low | Low | **High** (Section 9) |
| Predictability / debuggability | Total | High | Moderate | Low–moderate; distribution, not decision |
| Cold start | Instant | Instant | Instant | Fast (uniform → differentiated) |

Honest reading of that table:

- **Round-robin** is unbeatable on simplicity and predictability, and
  with homogeneous backends it is genuinely hard to beat. Scent routing's
  advantage appears only when backends differ in speed or change over
  time — and it pays for that advantage with parameters, state, and
  unpredictability.
- **Least-connections** reacts to congestion faster than scent routing
  (no trail inertia) and needs no tuning, but is blind to a backend that
  is slow-yet-not-busy (e.g. high fixed latency, low concurrency) and
  herds when counts are stale or synchronised.
- **Power-of-two-choices** gets most of least-connections' benefit with
  far less herding and minimal state, and in many real systems is the
  sweet spot. Scent routing's only clear edge over it is using *latency
  history*, which matters when in-flight count is a poor proxy for
  latency (heterogeneous request costs, downstream dependencies). Whether
  that edge outweighs the tuning burden is workload-dependent; this
  project does not claim it generally does.
- **Latency-EWMA pickers** (not tabulated) are the closest real-world
  relative: decaying per-backend latency estimates with greedy/randomised
  choice. Scent routing differs mainly in that the trail is an
  *accumulating reward* shaped by traffic volume, not an *estimate* of
  latency — which is exactly why it is rate-coupled (Section 9.1) and
  EWMA pickers largely are not. That is a point *against* scent routing
  as engineering, and *for* it as a study of emergent behaviour.

Benchmark numbers for scent vs. round-robin vs. least-connections under
the bundled simulation live in `bench/results.json` (produced by a real
run, not hand-written) and should be read with Section 13 in mind.

## 13. Honest limits

1. **Simulation only.** No real network, no real backends, no real
   traffic traces. Queueing is a simple latency-grows-with-load model.
   Results say something about the *mechanism*, nothing about any real
   deployment.
2. **Parameter sensitivity.** Behaviour depends materially on ρ, D, α,
   β, κ, ε, L_ref, tick cadence, and request rate (Section 9). Defaults
   are illustrative. Conclusions drawn at one operating point may not
   transfer.
3. **Rate coupling.** Deposits scale with traffic; evaporation scales
   with ticks. The same configuration is a different algorithm at a
   different request rate.
4. **No production claim.** No circuit breaker, no retries, no health
   checking, no warm start, no deposit caps, no authenticated reporting,
   no multi-router coordination, no persistence. Each absence is noted
   where it bites (Sections 8, 10.2, 11); together they disqualify this
   from production use as-is.
5. **Trusting inputs.** Lying about latency or failures poisons trails
   (Section 11.1). The model assumes honest, router-measured inputs.
6. **Emergent ≠ optimal.** Steady-state shares are whatever the feedback
   produces. The model optimises no stated objective and offers no
   optimality or fairness guarantee.
7. **Single-router view.** Multiple router instances each holding their
   own trails (the realistic deployment) are not modelled; their
   interaction (Section 11.2) could help or hurt and is unstudied here.

## 14. Conformance summary

An implementation conforms to this specification if it:

- initialises every trail to 1.0 and every in-flight count to 0;
- deposits exactly `D · L_ref / max(L, 1)` on success (defaults
  D = 1, L_ref = 50 ms);
- applies repellent `τ ← max(τ_min, 0.5τ)` and no deposit on failure;
- evaporates `τ ← max(τ_min, τ · (1 − ρ)^dt)` on `tick(dt)`;
- computes desirability `η = 1 / (1 + κ · n / capacity)`;
- chooses with `P(i) = ε/|E| + (1 − ε) · τ_i^α η_i^β / Σ τ^α η^β`;
- is deterministic given its seed, with a private RNG;
- raises `ValueError` on the invalid inputs listed in Section 4.

The Python implementation (`scent_routing/core.py`), the simulation
(`scent_routing/sim.py`), and the browser demo (`web/`) are all intended
to implement exactly these rules; the demo is an in-browser simulation of
the same formulas, labelled as such, not a separate algorithm.

## 15. References (background reading, not normative)

- Dorigo, M. & Stützle, T. — *Ant Colony Optimization* (MIT Press, 2004).
  The ACO deposit/evaporation framework this model adapts.
- Mitzenmacher, M. — "The Power of Two Choices in Randomized Load
  Balancing" (IEEE TPDS, 2001). Basis for the comparison in Section 12.
- Jain, R., Chiu, D. & Hawe, W. — "A Quantitative Measure of Fairness and
  Discrimination for Resource Allocation" (DEC TR-301, 1984). The Jain
  fairness index reported by the simulation.

No reference above endorses this document, and this document's use of
RFC-style formatting does not imply any relationship with the IETF.
