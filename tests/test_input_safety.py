import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from input_safety import INPUT_EVENT, InputDevice, InputSafetyError, confirm_alternatives, devices_from_udev, require_alternatives
from service_backend import ServiceBackend, prepare_activation
from transaction import Change


def device(number, bus, *roles, seat="seat0"):
    return InputDevice(f"/dev/input/event{number}", f"/devices/input{number}", seat, bus, frozenset(roles))


class InputSafetyTests(unittest.TestCase):
    def test_desktop_transport_combinations(self):
        for keyboard, pointer, blocked, missing in (
            ("bluetooth", "bluetooth", {"bluetooth"}, ("keyboard", "pointer")),
            ("usb", "usb", {"usb"}, ("keyboard", "pointer")),
            ("usb", "bluetooth", {"usb"}, ("keyboard",)),
            ("usb", "bluetooth", {"bluetooth"}, ("pointer",)),
            ("bluetooth", "usb", {"bluetooth"}, ("keyboard",)),
            ("bluetooth", "usb", {"usb"}, ("pointer",)),
        ):
            with self.subTest(keyboard=keyboard, pointer=pointer, blocked=blocked):
                devices = [device(0, keyboard, "keyboard"), device(1, pointer, "pointer")]
                with self.assertRaises(InputSafetyError) as failure:
                    require_alternatives(devices, blocked)
                self.assertEqual(failure.exception.roles, missing)

    def test_internal_keyboard_and_pointer_allow_both_external_buses_to_be_removed(self):
        internal = [device(0, "internal", "keyboard"), device(1, "internal", "pointer")]
        devices = internal + [device(2, "usb", "keyboard"), device(3, "bluetooth", "pointer")]
        self.assertEqual(require_alternatives(devices, {"usb", "bluetooth"}), internal)

    def test_missing_and_unknown_devices_do_not_count(self):
        devices = [device(1, "internal", "keyboard"), device(2, "unknown", "pointer")]
        with self.assertRaises(InputSafetyError) as failure:
            require_alternatives(devices)
        self.assertEqual(failure.exception.roles, ("pointer",))

    def test_each_seat_requires_its_own_keyboard_and_pointer(self):
        devices = [
            device(0, "internal", "keyboard"), device(1, "internal", "pointer"),
            device(2, "internal", "keyboard", seat="seat1"),
            device(3, "bluetooth", "pointer", seat="seat1"),
        ]
        with self.assertRaises(InputSafetyError) as failure:
            require_alternatives(devices)
        self.assertEqual(failure.exception.roles, ("pointer",))

    def test_touchscreen_counts_as_pointer_and_transport_comes_from_input_device(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for node, value in ((0, "0005"), (1, "0003"), (2, "0018"), (3, "0003")):
                path = root / f"event{node}" / "device/id"
                path.mkdir(parents=True)
                (path / "bustype").write_text(value + "\n")
            udev = "\n\n".join([
                "E: DEVNAME=/dev/input/event0\nE: DEVPATH=/devices/bluetooth\nE: ID_INPUT_KEYBOARD=1\nE: ID_BUS=usb",
                "E: DEVNAME=/dev/input/event1\nE: DEVPATH=/devices/bolt\nE: ID_INPUT_KEYBOARD=1",
                "E: DEVNAME=/dev/input/event2\nE: DEVPATH=/devices/touch\nE: ID_INPUT_TOUCHSCREEN=1",
                "E: DEVNAME=/dev/input/event3\nE: DEVPATH=/devices/ignored\nE: ID_INPUT_MOUSE=1\nE: LIBINPUT_IGNORE_DEVICE=1",
            ])
            devices = devices_from_udev(udev, root)
        self.assertEqual([item.bus for item in devices], ["bluetooth", "usb", "internal"])
        self.assertEqual(devices[2].roles, frozenset({"pointer"}))
        self.assertEqual(require_alternatives(devices), devices[1:])

    def test_live_confirmation_requires_keyboard_and_touch_activity(self):
        keyboard = device(0, "internal", "keyboard")
        touch = device(1, "internal", "pointer")
        kread, kwrite = os.pipe()
        tread, twrite = os.pipe()
        try:
            os.write(kwrite, INPUT_EVENT.pack(0, 0, 1, 42, 1))
            os.write(twrite, INPUT_EVENT.pack(0, 0, 1, 0x14A, 1))
        finally:
            os.close(kwrite)
            os.close(twrite)
        with patch("input_safety.os.open", side_effect=[kread, tread]):
            verified = confirm_alternatives([keyboard, touch], [keyboard, touch], timeout=0.2)
        self.assertEqual(verified, {keyboard: {"keyboard"}, touch: {"pointer"}})

    def test_ready_notice_is_sent_with_input_devices_open(self):
        keyboard = device(0, "usb", "keyboard")
        touch = device(1, "internal", "pointer")
        kread, kwrite = os.pipe()
        tread, twrite = os.pipe()
        notices = []

        def ready():
            notices.append("ready")
            os.write(kwrite, INPUT_EVENT.pack(0, 0, 1, 28, 1))
            os.write(twrite, INPUT_EVENT.pack(0, 0, 1, 0x14A, 1))

        try:
            with patch("input_safety.os.open", side_effect=[kread, tread]):
                verified = confirm_alternatives([keyboard, touch], [keyboard, touch], timeout=0.2, ready=ready)
        finally:
            os.close(kwrite)
            os.close(twrite)
        self.assertEqual(notices, ["ready"])
        self.assertEqual(verified, {keyboard: {"keyboard"}, touch: {"pointer"}})

    def test_plan_refuses_to_cut_the_only_keyboard_connection(self):
        backend = ServiceBackend()
        devices = [device(0, "bluetooth", "keyboard"), device(1, "usb", "pointer")]
        with (
            patch.object(backend, "read", return_value="active"),
            patch.object(backend, "input_devices", return_value=devices),
            patch("service_backend.power_profiles", return_value=["balanced"]),
        ):
            with self.assertRaises(InputSafetyError) as failure:
                prepare_activation({"power": "balanced", "services": {"bluetooth-radio": False}}, backend)
        self.assertEqual(failure.exception.roles, ("keyboard",))

    def test_losing_verified_input_during_activation_prevents_radio_write(self):
        keyboard = device(0, "internal", "keyboard")
        touch = device(1, "internal", "pointer")
        bluetooth = device(2, "bluetooth", "pointer")
        backend = ServiceBackend()
        backend.input_confirmation = {keyboard: {"keyboard"}, touch: {"pointer"}}
        with (
            patch.object(backend, "read", return_value="active"),
            patch.object(backend, "input_devices", side_effect=[[keyboard, touch, bluetooth], [keyboard, bluetooth]]),
            patch("service_backend.radio_write") as write,
        ):
            with self.assertRaises(InputSafetyError):
                backend.write("bluetooth-radio", "inactive")
        write.assert_not_called()

    def test_confirmation_failure_occurs_before_applying_any_profile_change(self):
        backend = ServiceBackend()
        devices = [
            device(0, "internal", "keyboard"),
            device(1, "internal", "pointer"),
            device(2, "bluetooth", "pointer"),
        ]
        with (
            patch.object(backend, "read", return_value="active"),
            patch.object(backend, "input_devices", return_value=devices),
            patch("service_backend.confirm_alternatives", side_effect=InputSafetyError({"pointer"})),
            patch("service_backend.apply") as apply,
        ):
            with self.assertRaises(InputSafetyError):
                backend.apply_changes([Change("power", "balanced"), Change("bluetooth-radio", "inactive")])
        apply.assert_not_called()
