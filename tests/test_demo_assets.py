"""Slice B asset tests: SPEC.md + web demo exist, self-contained, labelled.

These tests check the deliverables as files (existence, no external
resources, key labels/rules present). They do not execute the demo.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def read(path):
    return path.read_text(encoding="utf-8")


class TestAssetsExist(unittest.TestCase):
    def test_spec_exists(self):
        self.assertTrue((ROOT / "SPEC.md").is_file())

    def test_web_assets_exist(self):
        for name in ("index.html", "scent.js", "style.css"):
            with self.subTest(name=name):
                self.assertTrue((WEB / name).is_file(), name)

    def test_index_references_local_assets(self):
        html = read(WEB / "index.html")
        self.assertIn('href="style.css"', html)
        self.assertIn('src="scent.js"', html)


class TestNoExternalResources(unittest.TestCase):
    def test_no_external_urls_anywhere(self):
        for path in (WEB / "index.html", WEB / "scent.js", WEB / "style.css"):
            text = read(path)
            with self.subTest(path=path.name):
                self.assertNotIn("http://", text)
                self.assertNotIn("https://", text)
                # No protocol-relative or CDN-style references.
                self.assertIsNone(re.search(r'(?:src|href)\s*=\s*"//', text))
                self.assertNotIn("url(", text.replace(" ", ""))

    def test_favicon_is_inline_data_uri(self):
        html = read(WEB / "index.html")
        self.assertRegex(html, r'rel="icon"[^>]*href="data:image/png;base64,')


class TestDemoLabelsAndFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(WEB / "index.html")
        cls.js = read(WEB / "scent.js")
        cls.css = read(WEB / "style.css")

    def test_honest_simulation_label(self):
        self.assertIn("in-browser", self.html)
        self.assertIn("simulation", self.html)
        self.assertIn("not a production load balancer", self.html)

    def test_loading_state_first(self):
        self.assertIn("Loading simulation", self.html)

    def test_strategy_toggle_labels(self):
        for label in ("Scent routing", "Round-robin", "Least-connections"):
            with self.subTest(label=label):
                self.assertIn(label, self.html)
        for value in ('value="scent"', 'value="round_robin"',
                      'value="least_connections"'):
            with self.subTest(value=value):
                self.assertIn(value, self.html)

    def test_hotspot_and_controls(self):
        self.assertIn("hotspot shift", self.html.lower())
        self.assertIn('id="hotspot"', self.html)
        self.assertIn('id="pause"', self.html)
        self.assertIn('id="reset"', self.html)

    def test_live_metrics_labels(self):
        self.assertIn("Mean latency", self.html)
        self.assertIn("Load share by backend", self.html)
        self.assertIn('id="mean-latency"', self.html)
        self.assertIn('id="shares"', self.html)

    def test_status_in_words_with_live_region(self):
        self.assertIn('aria-live="polite"', self.html)
        self.assertIn('role="status"', self.html)
        # Status text is worded, and speed is described in words.
        self.assertIn("carries the largest share", self.js)
        self.assertIn("speedWord", self.js)

    def test_reduced_motion_respected(self):
        self.assertIn("prefers-reduced-motion", self.js)
        self.assertIn("prefers-reduced-motion", self.css)

    def test_keyboard_accessible_native_controls(self):
        self.assertIn('type="radio"', self.html)
        self.assertIn('type="button"', self.html)
        self.assertIn(":focus-visible", self.css)

    def test_js_mirrors_contract_rules(self):
        # Deposit formula, evaporation, desirability, exploration, repellent.
        self.assertIn("referenceLatencyMs: 50", self.js)
        self.assertIn("evaporation: 0.02", self.js)
        self.assertIn("exploration: 0.05", self.js)
        self.assertIn("congestionPenalty: 1.0", self.js)
        self.assertIn("minTrail: 0.01", self.js)
        self.assertIn("trail * 0.5", self.js)
        self.assertIn("inFlight / backend.capacity", self.js)
        self.assertIn("Math.max(latencyMs, 1)", self.js)

    def test_trail_thickness_encodes_pheromone(self):
        self.assertIn("stroke-width", self.js)
        self.assertIn("Trail thickness", self.html)


class TestSpecContent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = read(ROOT / "SPEC.md")

    def test_not_an_ietf_document(self):
        self.assertIn("not an IETF document", self.spec)
        self.assertIn("not an RFC", self.spec)

    def test_core_formulas_documented(self):
        self.assertIn("L_ref / max(L, 1)", self.spec)
        self.assertIn("(1 − ρ)^dt", self.spec)
        self.assertIn("1 / (1 + κ · n_i / capacity_i)", self.spec)
        self.assertIn("0.5 · τ_i", self.spec)

    def test_required_sections(self):
        for heading in (
            "Trail deposit",
            "Evaporation",
            "Congestion desirability",
            "Failure repellent",
            "Parameter sensitivity",
            "Adaptation behaviour",
            "Security and abuse",
            "trail poisoning",
            "Thundering herd",
            "oscillation",
            "Comparison with other strategies",
            "round-robin",
            "least-connections",
            "power-of-two-choices",
            "Honest limits",
            "not a production",
        ):
            with self.subTest(heading=heading):
                self.assertIn(heading.lower(), self.spec.lower())

    def test_parameter_table(self):
        for param in ("evaporation", "deposit", "exploration", "alpha",
                      "beta", "congestion_penalty", "min_trail"):
            with self.subTest(param=param):
                self.assertIn(param, self.spec)


if __name__ == "__main__":
    unittest.main()
