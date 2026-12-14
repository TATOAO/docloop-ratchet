import re
import unittest
from pathlib import Path

STATIC = Path(__file__).with_name("static")


class StaticTest(unittest.TestCase):
    def test_index_loads_script_and_style(self):
        html = (STATIC / "index.html").read_text()
        self.assertRegex(html, r'<script type="module" src="/static/app\.js">')
        self.assertIn('href="/static/style.css"', html)
        self.assertIn('name="viewport"', html)

    def test_app_uses_every_route_it_needs(self):
        js = (STATIC / "app.js").read_text()
        for route in ("/api/documents", "/jobs", "/renders/", "/compare", "/api/files/", "/api/jobs/"):
            self.assertIn(route, js)

    def test_style_has_dark_theme_and_narrow_layout(self):
        css = (STATIC / "style.css").read_text()
        self.assertIn("prefers-color-scheme: dark", css)
        self.assertIn('[data-theme="dark"]', css)
        self.assertRegex(css, r"@media \(max-width: \d+px\)")
        self.assertIn("prefers-reduced-motion", css)

    def test_text_from_documents_is_escaped(self):
        js = (STATIC / "app.js").read_text()
        self.assertIn("function esc(", js)
        self.assertNotRegex(js, re.compile(r"innerHTML\s*=\s*[^;]*\.title\b(?![^;]*esc\()"))


if __name__ == "__main__":
    unittest.main()
