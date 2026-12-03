import json
import os
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import profile_password
import service_backend
from input_safety import InputSafetyError
from transaction import MemoryBackend, TransactionError


class RecordedBackend(MemoryBackend):
    def __init__(self, state, fail_after_write=None):
        super().__init__(state)
        self.fail_after_write = fail_after_write
        self.writes = []

    def validate(self, key, value, planned=None):
        pass

    def write(self, key, value):
        super().write(key, value)
        self.writes.append((key, value))
        if self.fail_after_write == (key, value):
            raise RuntimeError("Simulated failure after writing")


class ActivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ), patch.object(sys, "path", sys.path[:]), patch("os.chdir"):
            cls.helper = runpy.run_path(str(SRC / "activate-helper"))

        gtk = SimpleNamespace(ApplicationWindow=object, Application=object, MessageType=Mock())
        modules = {
            "gi": SimpleNamespace(require_version=Mock()),
            "gi.repository": SimpleNamespace(Gtk=gtk, GLib=Mock(), Gio=Mock()),
        }
        with patch.dict(sys.modules, modules):
            cls.window_type = runpy.run_path(str(SRC / "main.py"))["Window"]

    def activate_window(self, window, name):
        window.run_system_task.side_effect = lambda _title, _message, task: task(lambda _event: None)
        window.inspect_activation.side_effect = lambda profile: self.window_type.inspect_activation(window, profile)
        return self.window_type.activate(window, name)

    def invoke_helper(self, profile, backend, *, lock_error=None, euid=0):
        activate = service_backend.activate
        with (
            patch.object(sys, "argv", ["activate-helper", json.dumps(profile)]),
            patch("os.geteuid", return_value=euid),
            patch("os.open", return_value=9) as opened,
            patch("os.close") as closed,
            patch("fcntl.flock", side_effect=lock_error) as locked,
            patch("service_backend.activate", side_effect=lambda request, *_args, **options: activate(request, backend, **options)),
            patch("service_backend.power_profiles", return_value=["balanced", "performance"]),
        ):
            self.opened, self.closed, self.locked = opened, closed, locked
            self.helper["main"]()

    def test_energy_only_uses_system_wide_lock(self):
        backend = RecordedBackend({"power": "balanced"})
        self.invoke_helper({"power": "performance", "services": {}}, backend)
        self.assertEqual(backend.writes, [("power", "performance")])
        self.assertEqual(self.opened.call_args.args[0], "/run/linux-mint-xfce-profile-manager.lock")
        self.locked.assert_called_once()
        self.closed.assert_called_once_with(9)

    def test_combined_profile_restores_services_and_power_after_write_failure(self):
        initial = {"power": "balanced", service_backend.CUPS: "inactive"}
        backend = RecordedBackend(initial, fail_after_write=("power", "performance"))
        with self.assertRaises(TransactionError) as raised:
            self.invoke_helper({"power": "performance", "services": {service_backend.CUPS: True}}, backend)
        self.assertEqual(raised.exception.rollback_errors, ())
        self.assertEqual(backend.state, initial)
        self.assertEqual(backend.writes, [
            (service_backend.CUPS, "active"),
            ("power", "performance"),
            ("power", "balanced"),
            (service_backend.CUPS, "inactive"),
        ])
        self.closed.assert_called_once_with(9)

    def test_busy_helper_refuses_both_profile_types_before_any_writes(self):
        for services in ({}, {service_backend.CUPS: True}):
            with self.subTest(services=services):
                backend = RecordedBackend({"power": "balanced", service_backend.CUPS: "inactive"})
                with self.assertRaisesRegex(RuntimeError, "Another activation is running"):
                    self.invoke_helper(
                        {"power": "performance", "services": services},
                        backend,
                        lock_error=BlockingIOError(),
                    )
                self.assertEqual(backend.writes, [])
                self.closed.assert_called_once_with(9)

    def test_helper_rejects_invalid_and_unauthorized_requests(self):
        backend = RecordedBackend({"power": "balanced"})
        with self.assertRaisesRegex(ValueError, "Unsupported request"):
            self.invoke_helper({"power": "balanced", "services": {service_backend.CUPS: "yes"}}, backend)
        self.opened.assert_not_called()
        with self.assertRaisesRegex(ValueError, "Administrator authorization required"):
            self.invoke_helper({"power": "balanced", "services": {}}, backend, euid=1000)
        self.opened.assert_not_called()
        self.assertEqual(backend.writes, [])

    def test_window_sends_both_profile_types_to_one_helper(self):
        for services in ({}, {service_backend.CUPS: True}):
            with self.subTest(services=services):
                profile = {"power": "balanced", "services": services}
                window = Mock(data={"profiles": {"Example": profile}})
                with (
                    patch("service_backend.prepare_activation"),
                    patch("service_backend.activate") as direct_activation,
                    patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout='{"skipped": {}}')) as launch,
                ):
                    self.activate_window(window, "Example")

                launch.assert_called_once()
                args = launch.call_args.args[0]
                self.assertEqual(args[:2], [
                    "/usr/bin/pkexec",
                    "/usr/lib/linux-mint-xfce-profile-manager/activate-helper",
                ])
                self.assertEqual(json.loads(args[2]), {**profile, "skip_unavailable": True})
                direct_activation.assert_not_called()
                window.commit_data.assert_called_once_with({
                    "profiles": {"Example": profile}, "last_power_profile": "Example",
                })

    def test_save_records_visible_wifi_even_when_its_switch_was_untouched(self):
        name = "Full power"
        window = Mock(
            selected=name,
            data={
                "profiles": {name: {"power": "performance", "services": {"rsync.service": True}}},
                "last_power_profile": name,
                "last_skipped_services": ["rsync.service"],
            },
            switch_baseline={"wifi-radio": True, "bluetooth-radio": True, "usb-connections": True},
            draft={"bluetooth-radio": False, "rsync.service": True},
        )
        window.name.get_text.return_value = name
        window.power.get_active_id.return_value = "performance"
        window.dirty.return_value = False

        self.assertTrue(self.window_type.save_profile(window))
        window.commit_data.assert_called_once_with({
            "profiles": {name: {"power": "performance", "services": {
                "wifi-radio": True, "bluetooth-radio": False, "usb-connections": True, "rsync.service": True,
            }}},
        })

    def test_resaved_profile_plans_wifi_on_after_another_profile_turns_it_off(self):
        name = "Full power"
        window = Mock(
            selected=name,
            data={"profiles": {name: {"power": "balanced", "services": {}}}},
            switch_baseline={"wifi-radio": True},
            draft={},
        )
        window.name.get_text.return_value = name
        window.power.get_active_id.return_value = "balanced"
        self.assertTrue(self.window_type.save_profile(window))
        profile = window.commit_data.call_args.args[0]["profiles"][name]
        backend = RecordedBackend({"wifi-radio": "inactive", "power": "power-saver"})
        with patch("service_backend.power_profiles", return_value=["balanced"]):
            service_backend.activate(profile, backend)
        self.assertEqual(backend.state, {"wifi-radio": "active", "power": "balanced"})

    def test_password_protects_activation_before_any_system_call(self):
        profile = {"power": "balanced", "services": {}}
        for approved in (False, True):
            with self.subTest(approved=approved):
                window = Mock(data={"profiles": {"Example": profile}, profile_password.KEY: object()})
                window.confirm_profile_password.return_value = approved
                with (
                    patch("service_backend.prepare_activation") as prepare,
                    patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout='{"skipped": {}}')) as launch,
                ):
                    self.activate_window(window, "Example")
                window.confirm_profile_password.assert_called_once()
                self.assertEqual(prepare.call_count, int(approved))
                self.assertEqual(launch.call_count, int(approved))
                if approved:
                    self.assertEqual(json.loads(launch.call_args.args[0][2]), {**profile, "skip_unavailable": True})

    def test_cancelled_or_wrong_password_cannot_disable_protection(self):
        verifier = profile_password.create("test credential")
        for entered in (None, ("different",), ("test credential",)):
            with self.subTest(entered=entered):
                data = {"profiles": {}, profile_password.KEY: verifier}
                window = Mock(data=data)
                window.ask_profile_password.return_value = entered
                window.confirm_profile_password.side_effect = (
                    lambda title: self.window_type.confirm_profile_password(window, title)
                )
                window.commit_data.side_effect = lambda updated: setattr(window, "data", updated) or True
                toggle = Mock()
                toggle.get_active.return_value = False
                self.window_type.set_password_protection(window, toggle)
                if entered == ("test credential",):
                    window.commit_data.assert_called_once_with({"profiles": {}})
                    toggle.set_active.assert_called_once_with(False)
                else:
                    window.commit_data.assert_not_called()
                    toggle.set_active.assert_called_once_with(True)

    def test_enabling_password_requires_a_matching_confirmation(self):
        for entered in (None, ("test credential", "different"), ("", ""), ("test credential", "test credential")):
            with self.subTest(entered=entered):
                window = Mock(data={"profiles": {}})
                window.ask_profile_password.return_value = entered
                window.commit_data.side_effect = lambda updated: setattr(window, "data", updated) or True
                toggle = Mock()
                toggle.get_active.return_value = True
                self.window_type.set_password_protection(window, toggle)
                if entered == ("test credential", "test credential"):
                    self.assertTrue(profile_password.verify(entered[0], window.data[profile_password.KEY]))
                    toggle.set_active.assert_called_once_with(True)
                else:
                    window.commit_data.assert_not_called()
                    toggle.set_active.assert_called_once_with(False)

    def test_window_keeps_saved_state_when_authorization_is_denied(self):
        profile = {"power": "balanced", "services": {}}
        window = Mock(data={"profiles": {"Example": profile}, "last_power_profile": "Previous"})
        window.t.side_effect = lambda _pl, en: en
        with (
            patch("service_backend.prepare_activation"),
            patch("subprocess.run", return_value=SimpleNamespace(returncode=126, stderr="")),
        ):
            self.activate_window(window, "Example")
        window.commit_data.assert_not_called()
        self.assertEqual(window.data["last_power_profile"], "Previous")
        self.assertIn("Authorization cancelled", window.message.call_args.args[1])

    def test_input_safety_message_blocks_activation_before_prompting_for_password(self):
        profile = {"power": "balanced", "services": {"bluetooth-radio": False}}
        window = Mock(data={"profiles": {"Example": profile}})
        window.t.side_effect = lambda _pl, en: en
        window.input_warning.side_effect = lambda roles, restored: self.window_type.input_warning(window, roles, restored)
        with (
            patch("service_backend.prepare_activation", side_effect=InputSafetyError({"keyboard"})),
            patch("subprocess.run") as launch,
        ):
            self.activate_window(window, "Example")
        launch.assert_not_called()
        window.commit_data.assert_not_called()
        title, details, _ = window.message.call_args.args
        self.assertEqual(title, "Bluetooth stays on")
        self.assertIn("USB or built-in keyboard", details)
        self.assertIn("The profile was not applied.", details)

    def test_partial_success_keeps_saved_settings_and_reports_what_was_skipped(self):
        profile = {"power": "balanced", "services": {"rsync.service": True}}
        skipped = {"rsync.service": "start-conditions"}
        window = Mock(data={"profiles": {"Example": profile}})
        window.t.side_effect = lambda _pl, en: en
        window.skipped_details.return_value = "Rsync server (start conditions unmet)"
        result = SimpleNamespace(returncode=0, stdout=json.dumps({"skipped": skipped}))
        with (
            patch("service_backend.prepare_activation"),
            patch("subprocess.run", return_value=result),
        ):
            self.activate_window(window, "Example")

        window.commit_data.assert_called_once_with({
            "profiles": {"Example": profile},
            "last_power_profile": "Example",
            "last_skipped_services": ["rsync.service"],
        })
        window.message.assert_called_once_with(
            "Profile partially applied. Skipped:", "Rsync server (start conditions unmet)",
        )

    def test_skipping_an_unavailable_service_does_not_prevent_rollback(self):
        initial = {"power": "balanced", service_backend.CUPS: "inactive"}
        backend = RecordedBackend(initial, fail_after_write=("power", "performance"))
        backend.unavailable_reason = Mock(side_effect=lambda key, _value: (
            "not-installed" if key == "rsync.service" else None
        ))
        profile = {
            "power": "performance",
            "services": {service_backend.CUPS: True, "rsync.service": True},
            "skip_unavailable": True,
        }
        with self.assertRaises(TransactionError) as error:
            self.invoke_helper(profile, backend)
        self.assertEqual(error.exception.rollback_errors, ())
        self.assertEqual(backend.state, initial)
        self.assertNotIn("rsync.service", {key for key, _ in backend.writes})

if __name__ == "__main__":
    unittest.main()
