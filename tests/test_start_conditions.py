import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from service_backend import ServiceBackend, activate, available_services


RSYNC = "rsync.service"


class StartConditionsTests(unittest.TestCase):
    def setUp(self):
        self.unit = {"LoadState": "loaded", "ActiveState": "inactive", "CanStart": "yes", "CanStop": "yes"}
        self.analysis = SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="rsync.service: ConditionPathExists=/etc/rsyncd.conf failed.",
        )

    def test_preflight_blocks_profile_without_starting_services_or_applying_power(self):
        with (
            patch("service_backend.read_unit", return_value=self.unit),
            patch("service_backend.subprocess.run", return_value=self.analysis) as run,
            patch("service_backend.power_profiles", return_value=["balanced"]),
            patch("power_backend.PowerBackend.write") as write_power,
        ):
            with self.assertRaisesRegex(RuntimeError, "/etc/rsyncd.conf"):
                activate({"power": "balanced", "services": {RSYNC: True}})
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], (
            "/usr/bin/systemd-analyze", "--system", f"--unit={RSYNC}", "condition",
        ))
        write_power.assert_not_called()

    def test_service_reappears_when_its_condition_becomes_true(self):
        with (
            patch("service_backend.CANDIDATES", {RSYNC: None}),
            patch("service_backend.read_unit_batch", return_value={RSYNC: self.unit}),
            patch("service_backend.read_unit", return_value=self.unit),
            patch("service_backend.subprocess.run", return_value=self.analysis),
        ):
            self.assertEqual(available_services(), {})
            self.analysis.returncode = 0
            self.assertEqual(available_services(), {RSYNC: "inactive"})

    def test_active_service_can_still_be_found_and_stopped(self):
        self.unit["ActiveState"] = "active"
        with (
            patch("service_backend.CANDIDATES", {RSYNC: None}),
            patch("service_backend.read_unit_batch", return_value={RSYNC: self.unit}),
            patch("service_backend.read_unit", return_value=self.unit),
            patch("service_backend.subprocess.run") as run,
        ):
            self.assertEqual(available_services(), {RSYNC: "active"})
            ServiceBackend().validate(RSYNC, "inactive")
        run.assert_not_called()

    def test_condition_tool_timeout_prevents_advertising_the_service(self):
        with (
            patch("service_backend.CANDIDATES", {RSYNC: None}),
            patch("service_backend.read_unit_batch", return_value={RSYNC: self.unit}),
            patch("service_backend.read_unit", return_value=self.unit),
            patch("service_backend.subprocess.run", side_effect=subprocess.TimeoutExpired("systemd-analyze", 5)),
        ):
            self.assertEqual(available_services(), {})
