import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from service_backend import activate, available_services


IIO = "iio-sensor-proxy.service"


class IioSensorTests(unittest.TestCase):
    def setUp(self):
        self.properties = {"LoadState": "loaded", "ActiveState": "inactive", "CanStart": "yes", "CanStop": "yes"}
        self.udev_output = ""

    def run_probe(self, *args, timeout):
        self.assertEqual(timeout, 5)
        if args == ("/usr/bin/udevadm", "info", "--export-db"):
            return self.udev_output
        self.assertEqual(args, ("/usr/bin/systemd-analyze", "--system", f"--unit={IIO}", "condition"))
        return ""

    def test_no_sensor_prevents_changes_even_for_a_previously_saved_setting(self):
        self.udev_output = f"E: IIO_SENSOR_PROXY_TYPE=\nE: SYSTEMD_WANTS={IIO}"
        profile = {"power": "balanced", "services": {IIO: True}}
        with (
            patch("service_backend.read_unit", return_value=self.properties),
            patch("service_backend.power_profiles", return_value=["balanced"]),
            patch("service_backend.cmd", side_effect=self.run_probe) as probe,
            patch("service_backend.ServiceBackend.write") as write,
        ):
            with self.assertRaisesRegex(RuntimeError, "No supported device detected"):
                activate(profile)
        probe.assert_called_once_with("/usr/bin/udevadm", "info", "--export-db", timeout=5)
        write.assert_not_called()

    def test_catalogue_tracks_detected_sensors(self):
        with (
            patch("service_backend.CANDIDATES", {IIO: None}),
            patch("service_backend.read_unit_batch", return_value={IIO: self.properties}),
            patch("service_backend.read_unit", return_value=self.properties),
            patch("service_backend.cmd", side_effect=self.run_probe),
        ):
            self.assertEqual(available_services(), {})
            self.udev_output = "P: /devices/test\nE: IIO_SENSOR_PROXY_TYPE=iio-poll-als"
            self.assertEqual(available_services(), {IIO: "inactive"})
            self.udev_output = ""
            self.assertEqual(available_services(), {})

    def test_catalogue_keeps_an_active_service_available_to_stop(self):
        self.properties["ActiveState"] = "active"
        with (
            patch("service_backend.CANDIDATES", {IIO: None}),
            patch("service_backend.read_unit_batch", return_value={IIO: self.properties}),
            patch("service_backend.read_unit", return_value=self.properties),
            patch("service_backend.cmd") as probe,
        ):
            self.assertEqual(available_services(), {IIO: "active"})
        probe.assert_not_called()
