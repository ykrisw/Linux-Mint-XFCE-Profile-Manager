import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from input_safety import devices_from_udev
import usb_startup


class UsbStartupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sys_devices = self.root / "devices"
        self.usb_devices = self.root / "usb"
        self.usb_devices.mkdir()
        self.state = self.root / "managed-ports.json"

    def input_devices(self, *specs):
        root = self.root / "input"
        records = []
        for number, (bus, kind, path) in enumerate(specs):
            entry = root / f"event{number}" / "device/id"
            entry.mkdir(parents=True, exist_ok=True)
            (entry / "bustype").write_text(bus)
            records.append(
                f"E: DEVNAME=/dev/input/event{number}\n"
                f"E: DEVPATH=/devices/{path}\n"
                f"E: ID_INPUT_{kind}=1"
            )
        return devices_from_udev("\n\n".join(records), root)

    def port(self, bus, controller, speed, number):
        hub = self.sys_devices / controller / f"usb{bus}"
        port = hub / f"{bus}-0:1.0/usb{bus}-port{number}"
        port.mkdir(parents=True)
        (hub / "speed").write_text(speed)
        link = self.usb_devices / hub.name
        if not link.exists():
            link.symlink_to(hub)
        disable = port / "disable"
        disable.write_text("1\n")
        return disable

    def test_keyboard_with_touchpad_or_touchscreen_is_sufficient(self):
        for kind in ("TOUCHPAD", "TOUCHSCREEN"):
            with self.subTest(kind=kind):
                devices = self.input_devices(
                    ("0011", "KEYBOARD", "platform/i8042/keyboard"),
                    ("0018", kind, "platform/i2c/control"),
                )
                self.assertFalse(usb_startup.needs_usb(devices))

    def test_no_usb_device_has_to_be_connected_at_startup(self):
        self.assertTrue(usb_startup.needs_usb([]))

    def test_each_role_requires_a_built_in_device(self):
        for specs in (
            (("0018", "TOUCHSCREEN", "platform/touch"),),
            (("0011", "KEYBOARD", "platform/keyboard"),),
            (("0003", "KEYBOARD", "pci/usb/keyboard"), ("0018", "TOUCHSCREEN", "platform/touch")),
            (("0011", "KEYBOARD", "platform/keyboard"), ("0003", "TOUCHSCREEN", "pci/usb/touch")),
            (("0011", "KEYBOARD", "virtual/input/keyboard"), ("0018", "TOUCHPAD", "platform/touch")),
        ):
            with self.subTest(specs=specs):
                self.assertTrue(usb_startup.needs_usb(self.input_devices(*specs)))

    def test_fail_open_for_udev_timeout_restores_only_managed_ports(self):
        managed = self.port(7, "pci/controller", "480", 2)
        unrelated = self.port(7, "pci/controller", "480", 3)
        other_protocol = self.port(8, "pci/controller", "5000", 2)
        self.state.write_text(json.dumps([["pci/controller", "480", 2]]))
        def restore(ports):
            return restore_ports(ports, self.usb_devices, self.sys_devices)

        restore_ports = usb_startup.restore_ports
        with (
            patch.object(usb_startup, "STATE", self.state),
            patch.object(usb_startup, "detect_input", side_effect=subprocess.TimeoutExpired("udevadm", 6)),
            patch.object(usb_startup, "restore_ports", side_effect=restore),
            patch("builtins.print"),
        ):
            self.assertEqual(usb_startup.main(), 0)
        self.assertEqual(managed.read_text(), "0\n")
        self.assertEqual(unrelated.read_text(), "1\n")
        self.assertEqual(other_protocol.read_text(), "1\n")

    def test_does_not_write_when_built_in_keyboard_and_touchscreen_are_present(self):
        devices = self.input_devices(
            ("0011", "KEYBOARD", "platform/keyboard"),
            ("0018", "TOUCHSCREEN", "platform/touch"),
        )
        self.state.write_text(json.dumps([["pci/controller", "480", 2]]))
        with (
            patch.object(usb_startup, "STATE", self.state),
            patch.object(usb_startup, "detect_input", return_value=devices),
            patch.object(usb_startup, "restore_ports") as restore,
        ):
            self.assertEqual(usb_startup.main(), 0)
        restore.assert_not_called()

    def test_does_not_probe_hardware_without_profile_managed_ports(self):
        with (
            patch.object(usb_startup, "STATE", self.state),
            patch.object(usb_startup, "detect_input") as detect,
            patch.object(usb_startup, "restore_ports") as restore,
        ):
            self.assertEqual(usb_startup.main(), 0)
        detect.assert_not_called()
        restore.assert_not_called()

    def test_refuses_ambiguous_port_without_preventing_other_recovery(self):
        first = self.port(4, "pci/controller", "480", 1)
        second = self.port(5, "pci/controller", "480", 1)
        unique = self.port(6, "pci/other", "480", 1)
        restored, failures = usb_startup.restore_ports(
            {("pci/controller", "480", 1), ("pci/other", "480", 1)},
            self.usb_devices, self.sys_devices,
        )
        self.assertEqual(restored, [("pci/other", "480", 1)])
        self.assertEqual(len(failures), 1)
        self.assertEqual(first.read_text(), "1\n")
        self.assertEqual(second.read_text(), "1\n")
        self.assertEqual(unique.read_text(), "0\n")
