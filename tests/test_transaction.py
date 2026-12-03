import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from transaction import Change, MemoryBackend, TransactionError, apply

class TransactionTests(unittest.TestCase):
    def test_success(self):
        backend = MemoryBackend({"a": "on", "b": "off"})
        self.assertEqual(apply([Change("a", "off"), Change("b", "on")], backend), {"a": "on", "b": "off"})
        self.assertEqual(backend.state, {"a": "off", "b": "on"})

    def test_partial_failure(self):
        class Failure(MemoryBackend):
            def write(self, key, value):
                super().write(key, value)
                if key == "b" and value == "on":
                    raise RuntimeError("simulated failure")
        backend = Failure({"a": "on", "b": "off"})
        with self.assertRaises(TransactionError) as ctx:
            apply([Change("a", "off"), Change("b", "on")], backend)
        self.assertFalse(ctx.exception.rollback_errors)
        self.assertEqual(backend.state, {"a": "on", "b": "off"})

    def test_rollback_failure(self):
        class Failure(MemoryBackend):
            def write(self, key, value):
                if key == "a" and value == "on":
                    raise RuntimeError("restoration refused")
                if key == "b":
                    raise RuntimeError("simulated failure")
                super().write(key, value)
        backend = Failure({"a": "on", "b": "off"})
        with self.assertRaises(TransactionError) as ctx:
            apply([Change("a", "off"), Change("b", "on")], backend)
        self.assertTrue(ctx.exception.rollback_errors)

    def test_service_started_by_an_earlier_change_is_already_satisfied(self):
        class Backend(MemoryBackend):
            def reconciles_service_state(self, key):
                return key == "colord"

            def write(self, key, value):
                if key == "colord":
                    raise AssertionError("colord is already running")
                super().write(key, value)
                if key == "cups":
                    self.state["colord"] = "active"

        backend = Backend({"cups": "inactive", "colord": "inactive", "wifi": "inactive"})
        apply([Change("cups", "active"), Change("colord", "active"), Change("wifi", "active")], backend)
        self.assertEqual(backend.state, {"cups": "active", "colord": "active", "wifi": "active"})

    def test_rollback_restores_service_triggered_during_transaction(self):
        class Backend(MemoryBackend):
            def reconciles_service_state(self, key):
                return key == "colord"

            def write(self, key, value):
                super().write(key, value)
                if key == "cups" and value == "active":
                    self.state["colord"] = "active"
                if key == "wifi" and value == "active":
                    raise RuntimeError("Wi-Fi rejected the operation")

        initial = {"cups": "inactive", "colord": "inactive", "wifi": "inactive"}
        backend = Backend(initial)
        with self.assertRaises(TransactionError) as ctx:
            apply([Change(key, "active") for key in initial], backend)
        self.assertFalse(ctx.exception.rollback_errors)
        self.assertEqual(backend.state, initial)

    def test_duplicate_rejected(self):
        backend = MemoryBackend({"a": "on"})
        with self.assertRaises(ValueError):
            apply([Change("a", "off"), Change("a", "on")], backend)
        self.assertEqual(backend.read("a"), "on")
