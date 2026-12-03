import sys
import unittest
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from service_backend import MissingUnit, ServiceBackend, lan_state, radio_write
from transaction import Change, TransactionError, apply


class Preview4NetworkTests(unittest.TestCase):
    @patch("service_backend.nm")
    @patch("service_backend.lan_device")
    def test_lan_rollback_reuses_original_device_and_profile(self, discover, nm):
        device = "eno1"
        uuid = "27403d68-f000-4012-96cb-3c54d4f13722"
        discover.return_value = (device, "connected", uuid)
        connection = "connected"

        def run_nm(*args):
            nonlocal connection
            if args == ("-g", "GENERAL.STATE", "device", "show", device):
                return {"connected": "100 (connected)", "disconnected": "30 (disconnected)"}[connection]
            if args == ("-t", "-e", "no", "-f", "UUID,DEVICE", "connection", "show", "--active"):
                return f"{uuid}:{device}"
            if args == ("device", "disconnect", device):
                connection = "disconnected"
                raise RuntimeError("Disconnected, but NetworkManager reported a failure")
            if args == ("connection", "up", "uuid", uuid, "ifname", device):
                connection = "connected"
                return ""
            self.fail(f"Unexpected nmcli arguments: {args}")

        nm.side_effect = run_nm
        with self.assertRaises(TransactionError) as error:
            apply([Change("lan-connection", "inactive")], ServiceBackend())
        self.assertEqual(connection, "connected")
        self.assertEqual(error.exception.rollback_errors, ())
        discover.assert_called_once_with()
        writes = [invoke for invoke in nm.call_args_list if invoke.args[0] != "-g" and invoke.args[0] != "-t"]
        self.assertEqual(writes, [
            call("device", "disconnect", device),
            call("connection", "up", "uuid", uuid, "ifname", device),
        ])

    @patch("service_backend.nm", return_value="20 (unavailable)")
    def test_unavailable_ethernet_can_be_selected_for_reconnect(self, nm):
        target = ("eno1", "disconnected", "27403d68-f000-4012-96cb-3c54d4f13722")
        self.assertEqual(lan_state(target[0], target[2]), "disconnected")
        radio_write("lan-connection", "active", target)
        nm.assert_called_with("connection", "up", "uuid", target[2], "ifname", target[0])

    @patch("service_backend.read_unit")
    def test_absent_weak_dependency_does_not_block_start(self, read_unit):
        unit = "switcheroo-control.service"

        def read(name):
            if name == unit:
                return {"ActiveState": "inactive", "CanStart": "yes", "Wants": "tmp.mount"}
            raise MissingUnit(name)

        read_unit.side_effect = read
        with patch("service_backend.require_start_conditions") as check:
            ServiceBackend().validate(unit, "active")
        check.assert_called_once_with(unit)
        self.assertEqual(read_unit.call_args_list, [call(unit), call("tmp.mount")])

    @patch("service_backend.read_unit")
    def test_absent_hard_dependency_blocks_start(self, read_unit):
        read_unit.side_effect = [
            {"ActiveState": "inactive", "CanStart": "yes", "Requires": "tmp.mount"},
            MissingUnit("tmp.mount"),
        ]
        with self.assertRaises(MissingUnit):
            ServiceBackend().validate("switcheroo-control.service", "active")
