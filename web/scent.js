"use strict";
/*
 * Scent Routing demo — in-browser simulation mirroring SPEC.md / CONTRACT.md.
 *
 * Rules implemented exactly as specified:
 *   trail starts at 1.0 per backend
 *   success deposit  = deposit * reference_latency / max(latency_ms, 1)
 *                      (deposit = 1, reference_latency = 50 ms)
 *   failure          = no deposit, trail *= 0.5 (repellent), floored at 0.01
 *   evaporation      = trail *= (1 - 0.02) per tick, floored at 0.01
 *   desirability     = 1 / (1 + congestion_penalty * in_flight / capacity)
 *   choice           = with prob. 0.05 uniform (exploration), else sampled
 *                      with weight trail^alpha * desirability^beta (alpha=beta=1)
 * Round-robin and least-connections are provided for comparison; trails are
 * still recorded under those strategies so switching back is meaningful, but
 * they do not influence those strategies' choices.
 *
 * This is a simulation, not a production load balancer.
 */

var PARAMS = {
  evaporation: 0.02,
  deposit: 1.0,
  referenceLatencyMs: 50,
  exploration: 0.05,
  alpha: 1.0,
  beta: 1.0,
  congestionPenalty: 1.0,
  minTrail: 0.01,
  failureRate: 0.02
};

/* Base latencies / capacities: heterogeneous backends, fastest first. */
var INITIAL_BACKENDS = [
  { id: "api-1", baseLatencyMs: 12, capacity: 1.4 },
  { id: "api-2", baseLatencyMs: 18, capacity: 1.2 },
  { id: "api-3", baseLatencyMs: 25, capacity: 1.0 },
  { id: "api-4", baseLatencyMs: 40, capacity: 0.9 },
  { id: "api-5", baseLatencyMs: 60, capacity: 0.8 },
  { id: "api-6", baseLatencyMs: 90, capacity: 0.7 }
];

var CLIENT_X = 70;
var BACKEND_X = 590;
var BACKEND_W = 150;
var ROW_Y = [70, 130, 190, 250, 310, 370];
var CLIENT_Y = [110, 210, 310];

var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

var state = null;

function freshState() {
  return {
    backends: INITIAL_BACKENDS.map(function (b, i) {
      return {
        id: b.id,
        baseLatencyMs: b.baseLatencyMs,
        capacity: b.capacity,
        trail: 1.0,
        inFlight: 0,
        completed: 0,
        y: ROW_Y[i]
      };
    }),
    strategy: "scent",
    shifted: false,
    paused: false,
    roundRobinNext: 0,
    completedTotal: 0,
    recentLatencies: [],
    ants: [],
    tickCount: 0
  };
}

/* ---------- routing rules (mirror SPEC.md) ---------- */

function desirability(backend) {
  return 1 / (1 + PARAMS.congestionPenalty * backend.inFlight / backend.capacity);
}

function chooseScent() {
  var backends = state.backends;
  if (Math.random() < PARAMS.exploration) {
    return backends[Math.floor(Math.random() * backends.length)];
  }
  var weights = backends.map(function (b) {
    return Math.pow(b.trail, PARAMS.alpha) *
           Math.pow(desirability(b), PARAMS.beta);
  });
  var total = weights.reduce(function (a, w) { return a + w; }, 0);
  var r = Math.random() * total;
  for (var i = 0; i < backends.length; i++) {
    r -= weights[i];
    if (r <= 0) return backends[i];
  }
  return backends[backends.length - 1];
}

function chooseBackend() {
  if (state.strategy === "round_robin") {
    var b = state.backends[state.roundRobinNext % state.backends.length];
    state.roundRobinNext += 1;
    return b;
  }
  if (state.strategy === "least_connections") {
    var best = state.backends[0];
    state.backends.forEach(function (candidate) {
      if (candidate.inFlight < best.inFlight) best = candidate;
    });
    return best;
  }
  return chooseScent();
}

/* Queueing: latency grows with in-flight load relative to capacity. */
function sampleLatency(backend) {
  var queueFactor = 1 + backend.inFlight / (4 * backend.capacity);
  var noise = 0.8 + Math.random() * 0.4; /* ±20% service noise */
  return backend.baseLatencyMs * queueFactor * noise;
}

function record(backend, latencyMs, success) {
  if (success) {
    backend.trail += PARAMS.deposit * PARAMS.referenceLatencyMs /
                     Math.max(latencyMs, 1);
  } else {
    backend.trail = Math.max(PARAMS.minTrail, backend.trail * 0.5);
  }
}

function evaporate() {
  state.backends.forEach(function (b) {
    b.trail = Math.max(PARAMS.minTrail, b.trail * (1 - PARAMS.evaporation));
  });
}

/* ---------- simulation step ---------- */

var svgNS = document.getElementById("stage").namespaceURI;

function makeSvg(tag, attrs) {
  var el = document.createElementNS(svgNS, tag);
  Object.keys(attrs).forEach(function (k) { el.setAttribute(k, attrs[k]); });
  return el;
}

function dispatch() {
  var backend = chooseBackend();
  var latency = sampleLatency(backend);
  var success = Math.random() >= PARAMS.failureRate;
  backend.inFlight += 1;

  var finish = function () {
    backend.inFlight -= 1;
    backend.completed += 1;
    state.completedTotal += 1;
    record(backend, latency, success);
    state.recentLatencies.push(latency);
    if (state.recentLatencies.length > 100) state.recentLatencies.shift();
  };

  if (reducedMotion.matches) {
    /* No travelling dots: count the request instantly. */
    finish();
    return;
  }

  var clientY = CLIENT_Y[Math.floor(Math.random() * CLIENT_Y.length)];
  var dot = makeSvg("circle", { r: 5, "class": "ant", cx: CLIENT_X, cy: clientY });
  document.getElementById("ants").appendChild(dot);
  state.ants.push({
    el: dot,
    fromX: CLIENT_X, fromY: clientY,
    toX: BACKEND_X, toY: backend.y,
    start: performance.now(),
    /* Visual travel time scales with latency but stays watchable. */
    duration: Math.min(1600, 350 + latency * 7),
    finish: finish
  });
}

function animateAnts(now) {
  state.ants = state.ants.filter(function (ant) {
    var t = (now - ant.start) / ant.duration;
    if (t >= 1) {
      ant.el.remove();
      ant.finish();
      return false;
    }
    var eased = t * t * (3 - 2 * t); /* smoothstep */
    ant.el.setAttribute("cx", ant.fromX + (ant.toX - ant.fromX) * eased);
    /* Slight arc so paths to different backends separate visually. */
    var arc = Math.sin(t * Math.PI) * 18;
    ant.el.setAttribute("cy",
      ant.fromY + (ant.toY - ant.fromY) * eased - arc);
    return true;
  });
}

/* ---------- rendering ---------- */

var trailEls = [];
var backendSubEls = [];
var shareRows = [];

function buildStage() {
  var trails = document.getElementById("trails");
  var clients = document.getElementById("clients");
  var backendsG = document.getElementById("backends");
  trails.textContent = "";
  clients.textContent = "";
  backendsG.textContent = "";
  trailEls = [];
  backendSubEls = [];

  CLIENT_Y.forEach(function (y) {
    clients.appendChild(makeSvg("circle",
      { cx: CLIENT_X, cy: y, r: 12, "class": "client-dot" }));
  });

  state.backends.forEach(function (b) {
    var line = makeSvg("line", {
      x1: CLIENT_X + 14, y1: 210, x2: BACKEND_X, y2: b.y,
      "class": "trail-line", "stroke-width": 1, opacity: 0.25
    });
    trails.appendChild(line);
    trailEls.push(line);

    backendsG.appendChild(makeSvg("rect", {
      x: BACKEND_X, y: b.y - 24, width: BACKEND_W, height: 48, rx: 8,
      "class": "backend-box"
    }));
    var name = makeSvg("text",
      { x: BACKEND_X + 12, y: b.y - 3, "class": "backend-name" });
    name.textContent = b.id;
    backendsG.appendChild(name);
    var sub = makeSvg("text",
      { x: BACKEND_X + 12, y: b.y + 15, "class": "backend-sub" });
    backendsG.appendChild(sub);
    backendSubEls.push(sub);
  });

  var tbody = document.querySelector("#shares tbody");
  tbody.textContent = "";
  shareRows = state.backends.map(function (b) {
    var tr = document.createElement("tr");
    tr.innerHTML =
      "<td></td><td></td><td></td><td></td>" +
      '<td class="bar-cell"><div class="bar-track">' +
      '<div class="bar-fill"></div></div></td>';
    tr.children[0].textContent = b.id;
    tbody.appendChild(tr);
    return {
      base: tr.children[1],
      trail: tr.children[2],
      share: tr.children[3],
      bar: tr.children[4].firstChild.firstChild
    };
  });
}

function speedWord(backend) {
  var sorted = state.backends.slice().sort(function (a, b) {
    return a.baseLatencyMs - b.baseLatencyMs;
  });
  var rank = sorted.indexOf(backend);
  if (rank < 2) return "fast";
  if (rank < 4) return "medium";
  return "slow";
}

function render() {
  var maxTrail = Math.max.apply(null,
    state.backends.map(function (b) { return b.trail; }).concat([1]));

  state.backends.forEach(function (b, i) {
    var strength = b.trail / maxTrail;
    trailEls[i].setAttribute("stroke-width", (0.75 + strength * 9).toFixed(2));
    trailEls[i].setAttribute("opacity", (0.12 + strength * 0.8).toFixed(2));
    backendSubEls[i].textContent =
      speedWord(b) + " · base " + b.baseLatencyMs + " ms · in-flight " + b.inFlight;

    var share = state.completedTotal === 0
      ? 0 : (b.completed / state.completedTotal) * 100;
    shareRows[i].base.textContent = b.baseLatencyMs + " ms (" + speedWord(b) + ")";
    shareRows[i].trail.textContent = b.trail.toFixed(2);
    shareRows[i].share.textContent = share.toFixed(1) + "%";
    shareRows[i].bar.style.width = share.toFixed(1) + "%";
  });

  var mean = state.recentLatencies.length === 0 ? null :
    state.recentLatencies.reduce(function (a, v) { return a + v; }, 0) /
    state.recentLatencies.length;
  document.getElementById("mean-latency").textContent =
    mean === null ? "—" : mean.toFixed(1) + " ms";
  document.getElementById("completed").textContent = String(state.completedTotal);
  document.getElementById("hotspot-state").textContent = state.shifted
    ? "Shifted (fast ⇄ slow swapped)" : "Original speeds";
}

var lastStatusAt = 0;
function setStatus(text) {
  document.getElementById("status").textContent = text;
  lastStatusAt = Date.now();
}

function strategyName() {
  if (state.strategy === "round_robin") return "Round-robin";
  if (state.strategy === "least_connections") return "Least-connections";
  return "Scent routing";
}

function periodicStatus() {
  /* Throttled, worded status — never colour alone, never chatty. */
  if (Date.now() - lastStatusAt < 6000 || state.completedTotal === 0) return;
  var leader = state.backends.slice().sort(function (a, b) {
    return b.completed - a.completed;
  })[0];
  var share = (leader.completed / state.completedTotal * 100).toFixed(0);
  var mean = state.recentLatencies.reduce(function (a, v) { return a + v; }, 0) /
             Math.max(1, state.recentLatencies.length);
  setStatus(strategyName() + " running: " + leader.id + " (" + speedWord(leader) +
    ", base " + leader.baseLatencyMs + " ms) carries the largest share, " +
    share + "% of " + state.completedTotal + " requests; mean latency " +
    mean.toFixed(1) + " ms.");
}

/* ---------- controls ---------- */

function hotspotShift() {
  var latencies = state.backends.map(function (b) { return b.baseLatencyMs; });
  var capacities = state.backends.map(function (b) { return b.capacity; });
  state.backends.forEach(function (b, i) {
    var mirror = state.backends.length - 1 - i;
    b.baseLatencyMs = latencies[mirror];
    b.capacity = capacities[mirror];
  });
  state.shifted = !state.shifted;
  setStatus("Hotspot shift triggered: fast and slow backends have swapped. " +
    (state.strategy === "scent"
      ? "Watch mean latency spike, then recover as trails re-form."
      : strategyName() + " has no trail memory, so watch how it copes."));
  render();
}

function reset() {
  var strategy = state.strategy;
  state = freshState();
  state.strategy = strategy;
  document.getElementById("ants").textContent = "";
  document.getElementById("pause").textContent = "Pause";
  document.getElementById("pause").setAttribute("aria-pressed", "false");
  buildStage();
  render();
  setStatus("Simulation reset. " + strategyName() +
    " running with original backend speeds; trails start equal at 1.00.");
}

/* ---------- main loop ---------- */

var lastDispatch = 0;
var lastTick = 0;
var lastRender = 0;

function frame(now) {
  requestAnimationFrame(frame);
  if (state.paused) return;
  animateAnts(now);
  if (now - lastDispatch > 110) {
    lastDispatch = now;
    dispatch();
    if (reducedMotion.matches) dispatch(); /* keep pace without travel time */
  }
  if (now - lastTick > 500) {
    lastTick = now;
    state.tickCount += 1;
    evaporate(); /* one evaporation tick per beat */
  }
  if (now - lastRender > 200) {
    lastRender = now;
    render();
    periodicStatus();
  }
}

function init() {
  state = freshState();
  buildStage();
  render();

  document.querySelectorAll('input[name="strategy"]').forEach(function (radio) {
    radio.addEventListener("change", function () {
      state.strategy = radio.value;
      setStatus("Strategy switched to " + strategyName() + "." +
        (state.strategy === "scent"
          ? " Choices now follow pheromone trails plus congestion repulsion."
          : " Trails keep recording but no longer influence choices."));
    });
  });

  document.getElementById("hotspot").addEventListener("click", hotspotShift);

  var pauseBtn = document.getElementById("pause");
  pauseBtn.addEventListener("click", function () {
    state.paused = !state.paused;
    pauseBtn.textContent = state.paused ? "Resume" : "Pause";
    pauseBtn.setAttribute("aria-pressed", String(state.paused));
    setStatus(state.paused ? "Simulation paused." : "Simulation resumed.");
  });

  document.getElementById("reset").addEventListener("click", reset);

  setStatus("Simulation running: scent routing, original backend speeds. " +
    "Trails thicken on fast paths; trigger a hotspot shift to watch adaptation.");
  requestAnimationFrame(frame);
}

/* Loading state is in the HTML ("Loading simulation…"); replace it once
   the DOM is ready so first paint never shows a blank, silent page. */
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
