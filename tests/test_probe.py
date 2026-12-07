import importlib.util
import tempfile
import unittest
from pathlib import Path

from projectmind.probe import adversarial_probe


class ProbeTests(unittest.TestCase):
    def test_probe_requires_local_target_and_explicit_side_effect_acknowledgment(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "--yes"):
                adversarial_probe("http://127.0.0.1:8000", Path(tmp))
            with self.assertRaisesRegex(ValueError, "remote probes are disabled"):
                adversarial_probe("https://example.com", Path(tmp), acknowledged=True)

    @unittest.skipIf(importlib.util.find_spec("playwright"), "Playwright is installed; run the browser-backed probe instead")
    def test_missing_browser_is_a_clean_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = adversarial_probe("http://127.0.0.1:8000", Path(tmp), acknowledged=True)
            self.assertEqual(result["status"], "skipped")
            self.assertTrue(result["reason"].startswith("skipped: browser not available"))
            self.assertEqual(result["findings"], [])


if __name__ == "__main__":
    unittest.main()
