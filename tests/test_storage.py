import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import profile_password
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

    def test_password_verifier_is_salted_and_persists_across_reopen(self):
        password = "Próba hasła 15"
        verifier = profile_password.create(password)
        self.assertNotEqual(verifier, profile_password.create(password))
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(storage, "PATH", Path(tmp) / "profiles.json"):
                storage.save({"profiles": {}, profile_password.KEY: verifier})
                self.assertNotIn(password, storage.PATH.read_text())
                self.assertEqual(storage.PATH.stat().st_mode & 0o777, 0o600)
                loaded = storage.load()[profile_password.KEY]
                self.assertTrue(profile_password.verify(password, loaded))
                self.assertFalse(profile_password.verify(password.lower(), loaded))

    def test_invalid_password_record_is_not_treated_as_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(storage, "PATH", Path(tmp) / "profiles.json"):
                storage.save({"profiles": {}, profile_password.KEY: None})
                with self.assertRaisesRegex(ValueError, "Invalid profile password record"):
                    storage.load()

    def test_invalid_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(storage, "PATH", Path(tmp) / "profiles.json"):
                storage.PATH.write_text("[]")
                with self.assertRaises(ValueError):
                    storage.load()

if __name__ == "__main__":
    unittest.main()
