"""Slice C web demo checks: files, honesty, accessibility, no externals."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def read(path):
    return path.read_text(encoding="utf-8")


class TestDemoFiles(unittest.TestCase):
    def test_files_exist(self):
        for name in ("index.html", "origami.js", "style.css"):
            self.assertTrue((WEB / name).is_file(), name)
        self.assertTrue((ROOT / "index.html").is_file())

    def test_root_redirects_to_web(self):
        html = read(ROOT / "index.html")
        self.assertIn("web/", html)
        self.assertIn("refresh", html)

    def test_zero_external_resources(self):
        for path in (WEB / "index.html", WEB / "origami.js",
                     WEB / "style.css", ROOT / "index.html"):
            # The SVG favicon's xmlns is a namespace name, never fetched.
            text = read(path).replace("http://www.w3.org/2000/svg", "")
            self.assertNotRegex(text, r"https?://", str(path))
            self.assertNotRegex(text, r'(?:src|href)\s*=\s*["\']//', str(path))


class TestDemoContent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(WEB / "index.html")
        cls.js = read(WEB / "origami.js")
        cls.css = read(WEB / "style.css")

    def test_honest_simulation_label(self):
        self.assertIn("simulation", self.html.lower())
        self.assertIn("not the Python", self.html)
        self.assertIn("simulation counter", self.html)

    def test_loading_state(self):
        self.assertIn('id="loading"', self.html)
        self.assertIn("loading", self.js)

    def test_crease_pattern_selector(self):
        self.assertIn('id="pattern"', self.html)
        self.assertIn("Crease pattern", self.html)
        self.assertIn("field names not stored", self.html)

    def test_partial_unfold_and_corrupt_controls(self):
        self.assertIn('id="corruptBtn"', self.html)
        self.assertIn("Partial unfold", self.js)
        self.assertIn("still folded flat", self.js)

    def test_fold_error_is_explicit_words(self):
        self.assertIn("UnfoldError: checksum mismatch", self.js)
        self.assertIn("never silent wrong data", self.js)
        self.assertIn("FoldError: pattern mismatch", self.js)

    def test_live_counters(self):
        for element_id in ("jsonBytes", "foldedBytes", "ratio"):
            self.assertIn(f'id="{element_id}"', self.html)
        self.assertIn("updateCounters", self.js)

    def test_status_words_live_region(self):
        self.assertIn('aria-live="polite"', self.html)
        self.assertIn('role="alert"', self.html)
        self.assertIn("Status:", self.js)

    def test_keyboard_and_reduced_motion(self):
        self.assertIn("prefers-reduced-motion", self.css)
        self.assertIn("prefers-reduced-motion", self.js)
        self.assertIn(":focus-visible", self.css)
        self.assertIn("keydown", self.js)
        # Real buttons/selects, not clickable divs.
        self.assertGreaterEqual(self.html.count("<button"), 4)
        self.assertGreaterEqual(self.html.count("<select"), 2)

    def test_folding_visualisation(self):
        self.assertIn("facet", self.css)
        self.assertIn(".shape.folded .facet", self.css)
        self.assertIn("rotateX", self.css)

    def test_js_implements_crc_and_segments(self):
        self.assertIn("crc32", self.js)
        self.assertIn("foldSegment", self.js)
        self.assertIn("unfoldSegment", self.js)
        self.assertIn("ORG1", self.js)


if __name__ == "__main__":
    unittest.main()
