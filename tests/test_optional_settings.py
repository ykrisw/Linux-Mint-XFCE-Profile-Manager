import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from service_backend import CUPS, MissingUnit, ServiceBackend, activate, prepare_activation

RSYNC = "rsync.service"
INACTIVE = {"ActiveState": "inactive", "CanStart": "yes", "CanStop": "yes"}


class OptionalSettingsTests(unittest.TestCase):
    def setUp(self):
        self.profile = {"power": "balanced", "services": {RSYNC: True}}
        self.conditions = SimpleNamespace(
            returncode=1, stdout="", stderr="ConditionPathExists=/etc/rsyncd.conf failed.\nConditions failed.",
        )

    @patch("service_backend.power_profiles", return_value=["balanced"])
    def test_unchanged_profile_retries_service_when_condition_becomes_true(self, _profiles):
        with (
            patch("service_backend.read_unit", return_value=INACTIVE),
            patch("service_backend.subprocess.run", return_value=self.conditions),
        ):
            result = prepare_activation(self.profile, ServiceBackend(), skip_unavailable=True)
            self.assertEqual(result.skipped, {RSYNC: "start-conditions"})
            self.assertEqual([change.key for change in result.changes], ["power"])
            self.conditions.returncode = 0
            result = prepare_activation(self.profile, ServiceBackend(), skip_unavailable=True)
        self.assertEqual(result.skipped, {})
        self.assertEqual([change.key for change in result.changes], [RSYNC, "power"])
        self.assertEqual(self.profile["services"], {RSYNC: True})

    @patch("service_backend.power_profiles", return_value=["balanced"])
    def test_missing_service_is_skipped_but_incomplete_group_still_fails(self, _profiles):
        with patch("service_backend.read_unit", side_effect=MissingUnit(RSYNC)):
            result = prepare_activation(self.profile, ServiceBackend(), skip_unavailable=True)
        self.assertEqual(result.skipped, {RSYNC: "not-installed"})
        self.profile["services"] = {CUPS: True}
        with patch("service_backend.read_unit", side_effect=[INACTIVE, MissingUnit("cups.socket"), INACTIVE]):
            with self.assertRaisesRegex(MissingUnit, "cups.socket"):
                prepare_activation(self.profile, ServiceBackend(), skip_unavailable=True)

    @patch("service_backend.power_profiles", return_value=["balanced"])
    def test_failed_condition_probe_is_not_a_skippable_unmet_condition(self, _profiles):
        self.conditions.stderr = "Unable to load unit"
        with (
            patch("service_backend.read_unit", return_value=INACTIVE),
            patch("service_backend.subprocess.run", return_value=self.conditions),
            patch("service_backend.ServiceBackend.write") as write,
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to load unit"):
                activate(self.profile, skip_unavailable=True)
        write.assert_not_called()

    @patch("service_backend.power_profiles", return_value=["balanced"])
    def test_connectivity_error_aborts_before_writing(self, _profiles):
        self.profile["services"] = {"lan-connection": True}
        with (
            patch("service_backend.lan_device", side_effect=RuntimeError("Ambiguous Ethernet device")),
            patch("service_backend.ServiceBackend.write") as write,
        ):
            with self.assertRaisesRegex(RuntimeError, "Ambiguous Ethernet device"):
                activate(self.profile, skip_unavailable=True)
        write.assert_not_called()

    @patch("service_backend.power_profiles", return_value=["balanced"])
    def test_missing_dependency_of_a_managed_service_remains_an_error(self, _profiles):
        def read(name):
            if name == RSYNC:
                return {**INACTIVE, "Requires": "network-online.target"}
            raise MissingUnit(name)

        self.conditions.returncode = 0
        with (
            patch("service_backend.read_unit", side_effect=read),
            patch("service_backend.subprocess.run", return_value=self.conditions),
        ):
            with self.assertRaisesRegex(MissingUnit, "network-online.target"):
                prepare_activation(self.profile, ServiceBackend(), skip_unavailable=True)
