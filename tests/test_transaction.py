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

    def test_duplicate_rejected(self):
        backend = MemoryBackend({"a": "on"})
        with self.assertRaises(ValueError):
            apply([Change("a", "off"), Change("a", "on")], backend)
        self.assertEqual(backend.read("a"), "on")
