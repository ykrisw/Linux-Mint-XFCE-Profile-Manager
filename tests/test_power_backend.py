import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from power_backend import PowerBackend

class PowerBackendTests(unittest.TestCase):
    @patch("power_backend.run")
    def test_read(self, run):
        run.return_value = SimpleNamespace(returncode=0, stdout="balanced\n")
        self.assertEqual(PowerBackend().read("power"), "balanced")
        run.assert_called_once_with("powerprofilesctl", "get")

    @patch("power_backend.run")
    def test_reject_service_write(self, run):
        with self.assertRaises(ValueError):
            PowerBackend().write("cups.service", "off")
        run.assert_not_called()

    @patch("power_backend.power_profiles", return_value=["balanced"])
    @patch("power_backend.run")
    def test_unavailable_mode(self, run, profiles):
        with self.assertRaises(ValueError):
            PowerBackend().write("power", "performance")
        run.assert_not_called()

    @patch("power_backend.power_profiles", return_value=["balanced", "performance"])
    @patch("power_backend.run")
    def test_write(self, run, profiles):
        run.return_value = SimpleNamespace(returncode=0)
        PowerBackend().write("power", "performance")
        run.assert_called_once_with("powerprofilesctl", "set", "performance")
