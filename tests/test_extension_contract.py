import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).parent.parent


class ExtensionContractTests(unittest.TestCase):
    def test_snapshot_id_is_scoped_to_page_load(self):
        relay = (ROOT / "chrome-extension" / "relay.js").read_text(encoding="utf-8")
        self.assertIn("const captureNonce = crypto.randomUUID();", relay)
        self.assertRegex(relay, re.compile(r"encode\(`\$\{captureNonce\}\\n\$\{payload\}`\)"))

    def test_extension_version_marks_idempotency_fix(self):
        manifest = json.loads((ROOT / "chrome-extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.3.5")
        self.assertEqual(manifest["content_scripts"][0]["js"], ["normalizer.js", "capture.js"])

        for filename in ("capture.js", "relay.js"):
            source = (ROOT / "chrome-extension" / filename).read_text(encoding="utf-8")
            self.assertIn(f'const VERSION = "{manifest["version"]}";', source)


if __name__ == "__main__":
    unittest.main()
