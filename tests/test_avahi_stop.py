import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from service_backend import AVAHI, ServiceBackend, UnitInTransition, UnitJobCancelled
from transaction import Change, MemoryBackend, TransactionError, apply

SOCKET = "avahi-daemon.socket"


class AvahiStopTests(unittest.TestCase):
    def test_socket_stops_before_daemon_and_cancelled_stop_is_retried_once(self):
        ok = SimpleNamespace(returncode=0, stderr="")
        cancelled = SimpleNamespace(returncode=1, stderr=f"Job for {AVAHI} canceled.\n")
        backend = ServiceBackend()
        with (
            patch.object(backend, "validate") as validate,
            patch.object(backend, "read_stable", return_value="mixed") as settle,
            patch("service_backend.subprocess.run", side_effect=[ok, cancelled, ok, ok]) as run,
        ):
            backend.write(AVAHI, "inactive")
        self.assertEqual([entry.args[0][3:] for entry in run.call_args_list], [
            ["stop", "--", SOCKET],
            ["stop", "--", AVAHI],
            ["stop", "--", SOCKET],
            ["stop", "--", AVAHI],
        ])
        self.assertEqual(validate.call_args_list, [call(AVAHI, "inactive"), call(AVAHI, "inactive")])
        settle.assert_called_once_with(AVAHI)

    def test_second_cancelled_job_is_not_retried(self):
        cancelled = SimpleNamespace(returncode=1, stderr=f"Job for {SOCKET} canceled.\n")
        backend = ServiceBackend()
        with (
            patch.object(backend, "validate"),
            patch.object(backend, "read_stable", return_value="active"),
            patch("service_backend.subprocess.run", return_value=cancelled) as run,
        ):
            with self.assertRaises(UnitJobCancelled):
                backend.write(AVAHI, "inactive")
        self.assertEqual(run.call_count, 2)

    def test_wait_distinguishes_transient_and_failed_service_states(self):
        backend = ServiceBackend()
        properties = [{"ActiveState": "deactivating"}, {"ActiveState": "inactive"}, {"ActiveState": "inactive"}]
        with (
            patch("service_backend.read_unit", side_effect=properties + [{"ActiveState": "inactive"}]),
            patch("service_backend.sleep") as sleep,
        ):
            self.assertEqual(backend.read_stable(AVAHI), "inactive")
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
