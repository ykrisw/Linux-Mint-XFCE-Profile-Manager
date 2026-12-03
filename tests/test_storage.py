import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import storage

class StorageTests(unittest.TestCase):
    def test_roundtrip_and_untouched_services(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(storage, "PATH", Path(tmp) / "config" / "profiles.json"):
                data = storage.load()
                self.assertEqual(data["profiles"], {})
                data["profiles"]["Router"] = {"power": "balanced", "services": {"cups.service": False}}
                storage.save(data)
                self.assertEqual(storage.load(), data)
                self.assertNotIn("bluetooth.service", storage.load()["profiles"]["Router"]["services"])

    def test_invalid_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(storage, "PATH", Path(tmp) / "profiles.json"):
                storage.PATH.write_text("[]")
                with self.assertRaises(ValueError):
                    storage.load()

if __name__ == "__main__":
    unittest.main()
