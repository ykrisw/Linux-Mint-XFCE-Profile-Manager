"""Profile policy for new external USB connections.

Changing a root hub's authorization default does not disconnect attached devices.
"""

import fcntl
import json
import os
from pathlib import Path
import tempfile

from input_safety import InputSafetyError, require_alternatives


USB = "usb-connections"
STATE = Path("/var/lib/linux-mint-xfce-profile-manager/usb-policy.json")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
USB_DEVICES = Path("/sys/bus/usb/devices")
SYS_DEVICES = Path("/sys/devices")
LOCK = "/run/linux-mint-xfce-profile-manager.lock"


class UsbInputSafetyError(InputSafetyError):
    pass


class UsbPolicyRollbackError(OSError):
    pass


def require_usb_alternatives(devices, blocked, verified=None):
    try:
        return require_alternatives(devices, blocked=blocked, verified=verified)
    except InputSafetyError as error:
        raise UsbInputSafetyError(error.roles) from error


class UsbPolicy:
    def __init__(self, state=STATE, boot_id=BOOT_ID, devices=USB_DEVICES, sys_devices=SYS_DEVICES):
        self.state = state
        self.boot_id = boot_id
        self.devices = devices
        self.sys_devices = sys_devices

    def controllers(self):
        hubs = {}
        ambiguous = set()
        for hub in self.devices.glob("usb[0-9]*"):
            setting = hub / "authorized_default"
            if not setting.is_file():
                continue
            try:
                path = hub.resolve(strict=True).parent.relative_to(self.sys_devices)
                identity = (str(path), (hub / "speed").read_text().strip())
            except (OSError, ValueError):
                continue
            if identity in hubs:
                ambiguous.add(identity)
            hubs[identity] = setting
        return {identity: setting for identity, setting in hubs.items() if identity not in ambiguous}

    def load(self):
        current_boot = self.boot_id.read_text().strip()
        try:
            data = json.loads(self.state.read_text())
        except FileNotFoundError:
            return current_boot, set(), False
        return data["boot"], {tuple(pair) for pair in data["hubs"]}, data["paused"]

    def save(self, boot, hubs, paused=False):
        self.state.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.state.parent, delete=False) as stream:
            name = Path(stream.name)
            try:
                json.dump({"boot": boot, "hubs": sorted(hubs), "paused": paused}, stream)
                stream.flush()
                os.fsync(stream.fileno())
                os.chmod(name, 0o644)
                os.replace(name, self.state)
            finally:
                name.unlink(missing_ok=True)

    def managed_hubs(self, controllers, hubs):
        return {key: controllers[key] for key in hubs if key in controllers}

    def state_for(self, controllers):
        boot, hubs, paused = self.load()
        if boot == self.boot_id.read_text().strip() and not paused:
            if any(path.read_text().strip() == "2" for path in self.managed_hubs(controllers, hubs).values()):
                return "inactive"
        return "active"

    def read(self):
        return self.state_for(self.controllers())

    def available(self):
        controllers = self.controllers()
        return self.state_for(controllers) == "inactive" or any(
            path.read_text().strip() == "1" for path in controllers.values()
        )

    def update_defaults(self, paths, old, new):
        changed = []
        try:
            for path in paths:
                if path.read_text().strip() != old:
                    continue
                changed.append(path)
                path.write_text(new + "\n")
                if path.read_text().strip() != new:
                    raise OSError("USB controller did not accept authorization policy")
        except OSError as exc:
            rollback_errors = []
            for path in reversed(changed):
                try:
                    if path.read_text().strip() == new:
                        path.write_text(old + "\n")
                    if path.read_text().strip() != old:
                        raise OSError("USB authorization default was not restored")
                except OSError as rollback:
                    rollback_errors.append(str(rollback))
            if rollback_errors:
                raise UsbPolicyRollbackError("; ".join(rollback_errors)) from exc
            raise

    def disable(self, *, remembered_only=False):
        boot, remembered, paused = self.load()
        current_boot = self.boot_id.read_text().strip()
        controllers = self.controllers()
        targets = self.managed_hubs(controllers, remembered) if remembered_only else controllers
        selected = {key: path for key, path in targets.items() if path.read_text().strip() == "1"}
        owned = self.managed_hubs(controllers, remembered) if boot == current_boot and not paused else {}
        previously_owned = {key for key, path in owned.items() if path.read_text().strip() == "2"}
        if not selected and not previously_owned:
            if remembered_only:
                return
            raise OSError("No USB controllers available for profile control")
        self.save(current_boot, set(selected) | previously_owned)
        try:
            self.update_defaults(selected.values(), "1", "2")
        except UsbPolicyRollbackError:
            raise
        except OSError:
            if remembered:
                self.save(boot, remembered, paused)
            else:
                self.state.unlink(missing_ok=True)
            raise

    def enable(self, *, pause=False):
        boot, hubs, paused = self.load()
        current_boot = self.boot_id.read_text().strip()
        if boot == current_boot and not paused:
            controllers = self.managed_hubs(self.controllers(), hubs)
            self.update_defaults(controllers.values(), "2", "1")
        if pause and hubs:
            self.save(current_boot, hubs, paused=True)
        else:
            self.state.unlink(missing_ok=True)

    def check_input(self, devices, *, startup=False, needs_usb=None):
        boot, hubs, paused = self.load()
        startup = startup or boot != self.boot_id.read_text().strip()
        if not hubs or (not startup and paused):
            return
        if startup:
            if needs_usb(devices):
                self.enable(pause=True)
            else:
                self.disable(remembered_only=True)
            return
        try:
            require_usb_alternatives(devices, {"usb"})
        except UsbInputSafetyError:
            self.enable(pause=True)


def run_locked(action):
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(LOCK, flags, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        return action()
    finally:
        os.close(descriptor)
