import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from service_backend import ServiceBackend, available_services


IPP = "ipp-usb.service"
USBMUX = "usbmuxd.service"


class UsbDevicesTests(unittest.TestCase):
    def test_catalogue_requires_a_matching_device_and_tracks_changes(self):
        output = "E: ID_USB_INTERFACES=:070102:\nE: SYSTEMD_WANTS=not-usbmuxd.service"
        props = {"LoadState": "loaded", "ActiveState": "inactive", "CanStart": "yes", "CanStop": "yes"}

        def command(*args, timeout):
            if args == ("/usr/bin/udevadm", "info", "--export-db"):
                return output
            self.assertEqual(args[-1], "condition")
            return ""

        with (
            patch("service_backend.CANDIDATES", {IPP: None, USBMUX: None}),
            patch("service_backend.read_unit_batch", return_value={IPP: props, USBMUX: props}),
            patch("service_backend.read_unit", return_value=props),
            patch("service_backend.cmd", side_effect=command),
        ):
            self.assertEqual(available_services(), {})
            output = "E: ID_USB_INTERFACES=:070102:070104:"
            self.assertEqual(available_services(), {IPP: "inactive"})
            output = "E: SYSTEMD_WANTS=ipp-usb.service another.service usbmuxd.service"
            self.assertEqual(available_services(), {IPP: "inactive", USBMUX: "inactive"})
            output = ""
            self.assertEqual(available_services(), {})

    def test_saved_request_is_rejected_when_usb_device_is_missing(self):
        props = {"ActiveState": "inactive", "CanStart": "yes"}
        for name in (IPP, USBMUX):
            with (
                self.subTest(name=name),
                patch("service_backend.read_unit", return_value=props),
                patch("service_backend.cmd", return_value="") as probe,
            ):
                with self.assertRaisesRegex(RuntimeError, "No supported device detected"):
                    ServiceBackend().validate(name, "active")
                probe.assert_called_once_with("/usr/bin/udevadm", "info", "--export-db", timeout=5)
