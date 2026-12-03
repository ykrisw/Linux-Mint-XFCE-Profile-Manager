import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from avahi_policy import AVAHI_UNITS, UNBLOCKED_INACTIVE, AvahiPolicy
from service_backend import AVAHI, ServiceBackend, UnitInTransition, UnitJobCancelled
from transaction import Change, MemoryBackend, TransactionError, apply

SOCKET = "avahi-daemon.socket"


class AvahiStopTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.policy = AvahiPolicy(Path(directory.name))

    def test_masks_are_loaded_before_replacing_pending_stop_jobs(self):
        def stop(action, units, *, job_mode):
            self.assertEqual((action, units, job_mode), ("stop", (SOCKET, AVAHI), "replace"))
            self.assertTrue(all(self.policy.owned(unit) for unit in AVAHI_UNITS))

        backend = ServiceBackend()
        with (
            patch("service_backend.AvahiPolicy", return_value=self.policy),
            patch("service_backend.read_unit", return_value={"LoadState": "masked"}),
            patch("service_backend.reload_systemd") as reload,
            patch.object(backend, "validate"),
            patch.object(backend, "change_units", side_effect=stop) as run,
        ):
            backend.write(AVAHI, "inactive")
        reload.assert_called_once()
        run.assert_called_once()

    def test_stop_failure_removes_only_new_masks(self):
        backend = ServiceBackend()
        with (
            patch("service_backend.AvahiPolicy", return_value=self.policy),
            patch("service_backend.read_unit", return_value={"LoadState": "masked"}),
            patch("service_backend.reload_systemd") as reload,
            patch.object(backend, "validate"),
            patch.object(backend, "change_units", side_effect=UnitJobCancelled("Job canceled")),
        ):
            with self.assertRaises(UnitJobCancelled):
                backend.write(AVAHI, "inactive")
        self.assertFalse(any(self.policy.owned(unit) for unit in AVAHI_UNITS))
        self.assertEqual(reload.call_count, 2)

    def test_leaves_an_administrator_mask_untouched(self):
        admin = self.policy.directory / SOCKET
        admin.symlink_to("/dev/null")
        with self.assertRaisesRegex(RuntimeError, "Existing systemd configuration"):
            self.policy.install()
        self.assertEqual(self.policy.remove(), [])
        self.assertEqual(admin.readlink(), Path("/dev/null"))

    def test_does_not_remove_an_administrator_replacement(self):
        self.policy.install()
        admin = self.policy.directory / SOCKET
        admin.unlink()
        admin.symlink_to("/dev/null")
        self.assertEqual(self.policy.remove(), [AVAHI])
        self.assertEqual(admin.readlink(), Path("/dev/null"))

    def test_wait_distinguishes_transient_and_failed_service_states(self):
        backend = ServiceBackend()
        properties = [{"ActiveState": "deactivating"}, {"ActiveState": "inactive"}, {"ActiveState": "inactive"}]
        with (
            patch("service_backend.read_unit", side_effect=properties + [{"ActiveState": "inactive"}]),
            patch("service_backend.sleep") as sleep,
        ):
            self.assertEqual(backend.read_stable(AVAHI), UNBLOCKED_INACTIVE)
        sleep.assert_called_once()
        with (
            patch.object(backend, "read", side_effect=UnitInTransition("Unit still starting")),
            patch("service_backend.monotonic", side_effect=[0, 5]),
        ):
            with self.assertRaises(UnitInTransition):
                backend.read_stable(AVAHI)
        with (
            patch("service_backend.read_unit", return_value={"ActiveState": "failed"}),
            patch("service_backend.sleep") as sleep,
        ):
            with self.assertRaisesRegex(RuntimeError, "Unstable service state"):
                backend.read_stable(AVAHI)
        sleep.assert_not_called()

    def test_rollback_waits_for_stable_state_before_writing(self):
        class Backend(MemoryBackend):
            def read_stable(self, key):
                if self.state[key] == "activating":
                    self.state[key] = "inactive"
                return self.read(key)

            def read(self, key):
                value = super().read(key)
                if value == "activating":
                    raise UnitInTransition(key)
                return value

            def write(self, key, value):
                if value == "inactive":
                    self.state[key] = "activating"
                    raise UnitJobCancelled("Job canceled")
                super().write(key, value)

        backend = Backend({AVAHI: "active"})
        with self.assertRaises(TransactionError) as error:
            apply([Change(AVAHI, "inactive")], backend)
        self.assertEqual(backend.state, {AVAHI: "active"})
        self.assertEqual(error.exception.rollback_errors, ())
