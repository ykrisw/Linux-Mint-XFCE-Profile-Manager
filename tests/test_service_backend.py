import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from service_backend import CUPS, BROWSED, GROUP, ServiceBackend, activate, supported
from transaction import MemoryBackend, TransactionError

class FakeBackend(MemoryBackend):
    def __init__(self, state):
        super().__init__(state)
        self.writes = []

    def validate(self, key, value, planned=None):
        pass

    def write(self, key, value):
        self.writes.append((key, value))
        super().write(key, value)

@patch("service_backend.power_profiles", return_value=["balanced"])
class ServiceTests(unittest.TestCase):
    def test_stop_order(self, profiles):
        backend = FakeBackend({CUPS: "active", BROWSED: "active", "power": "balanced"})
        activate({"power":"balanced","services":{CUPS:False,BROWSED:False}}, backend)
        self.assertEqual(backend.writes, [(BROWSED,"inactive"),(CUPS,"inactive")])

    def test_start_order(self, profiles):
        backend = FakeBackend({CUPS: "inactive", BROWSED: "inactive", "power": "balanced"})
        activate({"power":"balanced","services":{BROWSED:True,CUPS:True}}, backend)
        self.assertEqual(backend.writes, [(CUPS,"active"),(BROWSED,"active")])

    def test_no_implicit_stop(self, profiles):
        backend = FakeBackend({CUPS: "active", BROWSED: "active", "power": "balanced"})
        with self.assertRaises(ValueError):
            activate({"power":"balanced","services":{CUPS:False}}, backend)
        self.assertEqual(backend.writes, [])

    def test_conflict(self, profiles):
        backend = FakeBackend({CUPS: "active", BROWSED: "active", "power": "balanced"})
        with self.assertRaises(ValueError):
            activate({"power":"balanced","services":{CUPS:False,BROWSED:True}}, backend)
        self.assertEqual(backend.writes, [])

    def test_mixed_initial_state(self, profiles):
        backend = FakeBackend({CUPS: "mixed", BROWSED: "inactive", "power": "balanced"})
        with self.assertRaises(RuntimeError):
            activate({"power":"balanced","services":{CUPS:False}}, backend)
        self.assertEqual(backend.writes, [])

    def test_unsupported_unit(self, profiles):
        self.assertFalse(supported({"services":{"bluetooth.service":False}}))
        self.assertFalse(supported({"services":{"cups.socket":False}}))

    def test_partial_group_failure_restores(self, profiles):
        class Failure(FakeBackend):
            def write(self, key, value):
                if key == CUPS and value == "inactive":
                    super().write(key, "mixed")
                    raise RuntimeError("simulated partial group stop")
                super().write(key, value)
        initial = {CUPS:"active",BROWSED:"active","power":"balanced"}
        backend = Failure(initial)
        with self.assertRaises(TransactionError) as ctx:
            activate({"power":"balanced","services":{CUPS:False,BROWSED:False}}, backend)
        self.assertFalse(ctx.exception.rollback_errors)
        self.assertEqual(backend.state, initial)

    @patch("service_backend.read_unit")
    def test_group_read(self, read, profiles):
        read.side_effect = lambda unit: {"ActiveState":"active" if unit != "cups.path" else "inactive"}
        self.assertEqual(ServiceBackend().read(CUPS), "mixed")
        self.assertEqual({call.args[0] for call in read.call_args_list}, set(GROUP))
