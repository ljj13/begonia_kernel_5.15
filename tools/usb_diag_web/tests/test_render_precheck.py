"""Unittest wiring for tests/render_precheck.py (P1 item 9).

One real ephemeral server is started per test class; assertions below check
the precheck report without installing any optional package or using hardware.
"""
import importlib.util
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("usb_diag_web_render_precheck_script", _HERE / "render_precheck.py")
_PRECHECK = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_PRECHECK)


class RenderPrecheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = _PRECHECK.run_precheck()

    def test_get_root_and_ui_html_return_200_html_nonempty(self):
        reqs = self.report["http"]["requests"]
        self.assertEqual([r["path"] for r in reqs], ["/", "/ui.html"])
        for r in reqs:
            self.assertEqual(r["status"], 200, r)
            self.assertEqual(r["content_type"], "text/html; charset=utf-8")
            self.assertGreater(r["bytes"], 10000)
            self.assertTrue(r["ok"])

    def test_root_and_ui_alias_render_identically(self):
        self.assertTrue(self.report["http"]["root_equals_ui_html_render"])
        self.assertTrue(self.report["http"]["server_thread_stopped"])

    def test_all_referenced_static_assets_are_fetchable(self):
        assets = self.report["assets"]
        self.assertTrue(assets["ok"], assets["failures"])
        self.assertEqual(assets["failures"], [])
        for entry in assets["checked"]:
            self.assertTrue(entry["ok"], entry)

    def test_no_unresolved_template_placeholders(self):
        template = self.report["templates"]
        self.assertTrue(template["ok"])
        self.assertEqual(template["raw_unknown_placeholders"], {})
        self.assertEqual(template["served_unresolved_placeholders"], {})
        self.assertEqual(template["raw_known_placeholders"], {"__POLL_MS__": 1})
        self.assertEqual(template["substitution_present"], {"/": True, "/ui.html": True})

    def test_inline_javascript_passes_node_check_or_skips_with_reason(self):
        js = self.report["inline_js"]
        if js["status"] == "SKIPPED":
            self.assertTrue(js.get("reason"))
            return
        self.assertEqual(js["status"], "OK", js)
        scripts = [b for b in js["blocks"] if b.get("kind") in ("classic-js", "module")]
        self.assertGreaterEqual(len(scripts), 1)
        for block in scripts:
            self.assertEqual(block.get("node_check_returncode"), 0, block)
            self.assertTrue(block["ok"])

    def test_optional_playwright_is_informational(self):
        pw = self.report["playwright"]
        self.assertIn(pw["status"], ("SKIPPED", "RENDERED", "UNAVAILABLE", "FAILED"))
        if pw["status"] == "SKIPPED":
            self.assertIn("not installed", pw["reason"])
        if pw["status"] == "RENDERED":
            self.assertTrue(pw["ok"])
            self.assertEqual(pw["http_status"], 200)
        if pw["status"] == "FAILED":
            self.fail(pw)

    def test_overall_precheck_passes_without_exceptions(self):
        self.assertTrue(self.report["ok"], self.report["failures"])
        self.assertEqual(self.report["failures"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
