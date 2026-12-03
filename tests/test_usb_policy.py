from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from input_safety import InputDevice
from service_backend import ServiceBackend, prepare_activation
from transaction import Change
from usb_policy import USB, UsbInputSafetyError, UsbPolicy
from usb_startup import needs_usb


def controls(bus, *, touch=False):
    return [
        InputDevice("/dev/input/event1", "/devices/keyboard", "seat0", bus, frozenset({"keyboard"})),
        InputDevice("/dev/input/event2", "/devices/pointer", "seat0", bus, frozenset({"pointer"}), touch),
    ]


class UsbPolicyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.boot = root / "boot-id"
        self.boot.write_text("boot-one")
        self.devices = root / "devices"
        self.links = root / "usb"
        self.links.mkdir()
        self.policy = UsbPolicy(root / "state/usb.json", self.boot, self.links, self.devices)

    def hub(self, number, *, speed="480", prefix="pci/controller", default="1"):
        hub = self.devices / prefix / f"usb{number}"
        hub.mkdir(parents=True)
        (self.links / hub.name).symlink_to(hub)
        (hub / "speed").write_text(speed)
        (hub / "authorized_default").write_text(default)
        return hub / "authorized_default"

    def test_blocks_new_connections_without_touching_connected_devices(self):
        controller = self.hub(1)
        disk = controller.parent / "1-1"
        disk.mkdir()
        active = disk / "authorized"
        active.write_text("1")
        self.assertEqual(self.policy.read(), "active")
        self.policy.disable()
        self.assertEqual(self.policy.read(), "inactive")
        self.assertEqual(controller.read_text().strip(), "2")
        self.assertEqual(active.read_text(), "1")
        self.policy.enable()
        self.assertEqual(controller.read_text().strip(), "1")
        self.assertFalse(self.policy.state.exists())

    def test_does_not_change_an_external_authorization_policy(self):
        deny_all = self.hub(1, default="0")
        internal_only = self.hub(2, speed="5000", default="2")
        open_hub = self.hub(3, prefix="pci/other")
        self.policy.disable()
        self.policy.enable()
        self.assertEqual(deny_all.read_text(), "0")
        self.assertEqual(internal_only.read_text(), "2")
        self.assertEqual(open_hub.read_text().strip(), "1")

    def test_usb_only_dell_can_reject_profile_before_side_effects(self):
        self.hub(1)
        backend = ServiceBackend()
        backend.usb = self.policy
        with (
            patch.object(backend, "input_devices", return_value=controls("usb")),
            patch("service_backend.power_profiles", return_value=["balanced"]),
        ):
            with self.assertRaises(UsbInputSafetyError):
                prepare_activation({"power": "balanced", "services": {USB: False}}, backend)
        self.assertFalse(self.policy.state.exists())

    def test_combined_off_cannot_rely_on_bluetooth_as_an_alternative(self):
        self.hub(1)
        backend = ServiceBackend()
        backend.usb = self.policy
        with patch.object(backend, "input_devices", return_value=controls("bluetooth")):
            backend.validate(USB, "inactive")
            with self.assertRaises(UsbInputSafetyError):
                backend.validate(USB, "inactive", {"bluetooth-radio": "inactive"})

    def test_disconnect_after_live_check_blocks_the_write(self):
        self.hub(1)
        backend = ServiceBackend()
        backend.usb = self.policy
        internal = controls("internal", touch=True)
        with (
            patch.object(backend, "input_devices", side_effect=[internal, internal, internal[:1]]),
            patch("service_backend.confirm_alternatives", return_value={item: item.roles for item in internal}),
        ):
            with self.assertRaises(RuntimeError) as error:
                backend.apply_changes([Change(USB, "inactive")])
        self.assertIsInstance(error.exception.__cause__, UsbInputSafetyError)
        self.assertFalse(self.policy.state.exists())

    def test_reboot_applies_saved_policy_only_with_built_in_touch_controls(self):
        hub = self.hub(1)
        self.policy.disable()
        self.boot.write_text("boot-two")
        hub.write_text("1")
        self.policy.check_input(controls("usb"), startup=True, needs_usb=needs_usb)
        self.assertEqual(self.policy.read(), "active")
        self.assertEqual(hub.read_text(), "1")
        self.policy.check_input(controls("internal", touch=True), needs_usb=needs_usb)
        self.assertEqual(hub.read_text(), "1")
        self.boot.write_text("boot-three")
        self.policy.check_input(controls("internal", touch=True), startup=True, needs_usb=needs_usb)
        self.assertEqual(self.policy.read(), "inactive")
        self.assertEqual(hub.read_text().strip(), "2")

    def test_reboot_fallback_does_not_take_ownership_of_an_admin_rule(self):
        hub = self.hub(1)
        self.policy.disable()
        self.boot.write_text("boot-two")
        self.policy.check_input([], startup=True, needs_usb=needs_usb)
        self.policy.enable()
        self.assertEqual(hub.read_text().strip(), "2")

    def test_input_loss_reopens_usb_for_new_devices(self):
        hub = self.hub(1)
        self.policy.disable()
        self.policy.check_input(controls("bluetooth"))
        self.assertEqual(hub.read_text().strip(), "2")
        self.policy.check_input([])
        self.assertEqual(hub.read_text().strip(), "1")
        self.assertEqual(self.policy.read(), "active")

    def test_write_failure_restores_earlier_controllers_and_saved_state(self):
        first = self.hub(1, prefix="pci/first")
        second = self.hub(2, prefix="pci/second")
        original = Path.write_text

        def write_text(path, value, *args, **kwargs):
            if path == second or path.resolve() == second:
                raise PermissionError("controller refused")
            return original(path, value, *args, **kwargs)

        with patch.object(Path, "write_text", write_text):
            with self.assertRaises(PermissionError):
                self.policy.disable()
        self.assertEqual(first.read_text().strip(), "1")
        self.assertFalse(self.policy.state.exists())
