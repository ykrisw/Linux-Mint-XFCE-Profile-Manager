import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from avahi_policy import AvahiPolicy
from service_backend import BROWSED, CUPS, GROUP, ServiceBackend, activate, members


AVAHI = "avahi-daemon.service"


class DependentStopTests(unittest.TestCase):
    def test_profile_stops_print_discovery_before_stopping_avahi(self):
        active = {*GROUP, BROWSED, *members(AVAHI)}
        stops = []
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        policy = AvahiPolicy(Path(directory.name))

        def inspect(unit):
            props = {
                "ActiveState": "active" if unit in active else "inactive",
                "CanStop": "yes",
                "CanStart": "yes",
            }
            if unit in members(AVAHI) and policy.owned(unit):
                props["LoadState"] = "masked"
            if unit == BROWSED:
                props["Wants"] = f"{CUPS} {AVAHI}"
            if unit == AVAHI:
                props["WantedBy"] = BROWSED
            return props

        def run(args, **kwargs):
            self.assertEqual(args[:2], ["/usr/bin/systemctl", "--no-ask-password"])
            self.assertEqual(args[2], "--job-mode=replace" if AVAHI in args[5:] else "--job-mode=fail")
            if args[3] == "stop":
                stops.extend(args[5:])
                active.difference_update(args[5:])
            else:
                self.assertEqual(args[3], "start")
                active.update(args[5:])
            return SimpleNamespace(returncode=0)

        backend = ServiceBackend()
        profile = {"power": "balanced", "services": {AVAHI: False, CUPS: False, BROWSED: False}}
        with (
            patch("service_backend.AvahiPolicy", return_value=policy),
            patch("service_backend.reload_systemd"),
            patch("service_backend.read_unit", side_effect=inspect),
            patch("service_backend.power_profiles", return_value=["balanced"]),
            patch("power_backend.PowerBackend.read", return_value="balanced"),
            patch("service_backend.require_start_conditions"),
            patch("service_backend.subprocess.run", side_effect=run),
        ):
            activate(profile, backend)
        self.assertLess(stops.index(BROWSED), stops.index(AVAHI))
        self.assertFalse(active)
        self.assertFalse(backend.stop_targets)

    def test_unplanned_or_still_active_dependent_blocks_stopping_avahi(self):
        for targets, state in ((frozenset(), "inactive"), (frozenset({BROWSED}), "active")):
            with self.subTest(targets=targets, state=state):
                backend = ServiceBackend()
                backend.stop_targets = targets
                props = {
                    AVAHI: {"ActiveState": "active", "CanStop": "yes", "WantedBy": BROWSED},
                    BROWSED: {"ActiveState": state},
                }
                with (
                    patch("service_backend.read_unit", side_effect=props.__getitem__),
                    patch("service_backend.subprocess.run") as run,
                ):
                    with self.assertRaisesRegex(RuntimeError, f"Dependent unit requires review: {BROWSED}"):
                        backend.write(AVAHI, "inactive")
                run.assert_not_called()
