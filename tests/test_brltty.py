import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from service_backend import ServiceBackend, activate


BRLTTY = "brltty.service"
UDEV_SETTLE = "systemd-udev-settle.service"


class BrlttyTests(unittest.TestCase):
    @patch("service_backend.subprocess.run")
    def test_inactive_optional_udev_settle_allows_brltty_activation(self, run):
        units = {
            BRLTTY: {
                "LoadState": "loaded",
                "ActiveState": "inactive",
                "CanStart": "yes",
                "Wants": UDEV_SETTLE,
            },
            UDEV_SETTLE: {
                "LoadState": "loaded",
                "ActiveState": "inactive",
                "Type": "oneshot",
            },
        }
        starts = []

        def systemctl(args, **kwargs):
            if args[0] == "/usr/bin/systemd-analyze":
                self.assertEqual(args[1:], ("--system", f"--unit={BRLTTY}", "condition"))
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            self.assertEqual(args[0], "/usr/bin/systemctl")
            if args[1] == "show":
                self.assertIn("Type", args[2].split("=", 1)[1].split(","))
                props = units[args[-1]]
                return SimpleNamespace(
                    returncode=0,
                    stdout="\n".join(f"{key}={value}" for key, value in props.items()),
                    stderr="",
                )
            self.assertIn("start", args)
            unit = args[-1]
            starts.append(unit)
            self.assertEqual(unit, BRLTTY)
            units[unit]["ActiveState"] = "active"
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        run.side_effect = systemctl
        with (
            patch("service_backend.power_profiles", return_value=["balanced"]),
            patch("power_backend.PowerBackend.read", return_value="balanced"),
            patch("power_backend.PowerBackend.write") as write_power,
        ):
            activate({"power": "balanced", "services": {BRLTTY: True}})
        self.assertEqual(starts, [BRLTTY])
        write_power.assert_not_called()

    def test_other_inactive_dependencies_still_block_start(self):
        cases = (
            (BRLTTY, "Requires", UDEV_SETTLE, "oneshot", "inactive"),
            (BRLTTY, "Requisite", UDEV_SETTLE, "oneshot", "inactive"),
            (BRLTTY, "BindsTo", UDEV_SETTLE, "oneshot", "inactive"),
            (BRLTTY, "Wants", "other.service", "oneshot", "inactive"),
            ("colord.service", "Wants", UDEV_SETTLE, "oneshot", "inactive"),
            (BRLTTY, "Wants", UDEV_SETTLE, "simple", "inactive"),
            (BRLTTY, "Wants", UDEV_SETTLE, "oneshot", "failed"),
        )
        for service, relation, dependency, unit_type, state in cases:
            with self.subTest(service=service, relation=relation, dependency=dependency, unit_type=unit_type, state=state):
                with patch("service_backend.read_unit", side_effect=[
                    {"ActiveState": "inactive", "CanStart": "yes", relation: dependency},
                    {"ActiveState": state, "Type": unit_type},
                ]):
                    with self.assertRaisesRegex(RuntimeError, "Dependency not active"):
                        ServiceBackend().validate(service, "active")
