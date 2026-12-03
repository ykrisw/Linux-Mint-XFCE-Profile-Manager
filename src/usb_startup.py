"""Restore access to profile-managed USB ports when built-in controls are missing."""

import json
from pathlib import Path
import subprocess
import sys

from input_safety import ROLES, InputSafetyError, devices_from_udev, require_alternatives
from usb_policy import UsbPolicy, run_locked
from avahi_policy import AvahiPolicy


STATE = Path("/var/lib/linux-mint-xfce-profile-manager/usb-disabled-ports.json")
SYS_DEVICES = Path("/sys/devices")
USB_DEVICES = Path("/sys/bus/usb/devices")


def needs_usb(devices):
    internal_roles = {}
    for device in devices:
        if device.bus != "internal" or not device.path.startswith("/devices/"):
            continue
        if device.path.startswith("/devices/virtual/"):
            continue
        internal_roles[device] = device.roles & (ROLES if device.touch_control else {"keyboard"})
    try:
        require_alternatives(devices, blocked={"usb", "bluetooth"}, verified=internal_roles)
    except InputSafetyError:
        return True
    return False


def read_managed_ports(state):
    try:
        entries = json.loads(state.read_text())
    except FileNotFoundError:
        return set()
    if not isinstance(entries, list):
        raise ValueError("Invalid managed USB port list")
    ports = set()
    for entry in entries:
        if not isinstance(entry, list) or len(entry) != 3:
            raise ValueError("Invalid managed USB port")
        controller, speed, number = entry
        if (
            not isinstance(controller, str) or not isinstance(speed, str) or
            type(number) is not int or number < 1
        ):
            raise ValueError("Invalid managed USB port identity")
        ports.add((controller, speed, number))
    return ports


def root_ports(usb_devices, sys_devices):
    """Identify root ports independently of Linux's USB bus numbering."""
    ports = {}
    for hub in usb_devices.glob("usb[0-9]*"):
        try:
            controller = hub.resolve(strict=True).parent.relative_to(sys_devices).as_posix()
            speed = (hub / "speed").read_text().strip()
            for port in hub.glob("*:1.0/*-port[0-9]*"):
                disable = port / "disable"
                if not disable.is_file():
                    continue
                number = int(port.name.rsplit("-port", 1)[1])
                ports.setdefault((controller, speed, number), []).append(disable)
        except (OSError, ValueError):
            continue
    return ports


def restore_ports(ports, usb_devices=USB_DEVICES, sys_devices=SYS_DEVICES):
    available = root_ports(usb_devices, sys_devices)
    restored = []
    failures = []
    for identity in sorted(ports):
        matches = available.get(identity, [])
        if len(matches) != 1:
            failures.append(f"USB port unavailable or ambiguous: {identity}")
            continue
        disable = matches[0]
        try:
            if disable.read_text().strip() != "0":
                disable.write_text("0\n")
                if disable.read_text().strip() != "0":
                    raise OSError("USB port is still disabled")
                restored.append(identity)
        except OSError as exc:
            failures.append(f"Could not restore USB port {identity}: {exc}")
    return restored, failures


def detect_input(*, settle=True):
    if settle:
        subprocess.run(["/usr/bin/udevadm", "settle", "--timeout=5"], check=True, timeout=6)
    result = subprocess.run(
        ["/usr/bin/udevadm", "info", "--export-db"],
        check=True, capture_output=True, text=True, timeout=5,
    )
    return devices_from_udev(result.stdout)


def main():
    ports = read_managed_ports(STATE)
    if not ports:
        return 0
    try:
        devices = detect_input()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        devices = []  # Incomplete detection must leave a way to plug in input devices.
    if not needs_usb(devices):
        return 0
    restored, failures = restore_ports(ports)
    if restored:
        print("USB restored at startup because built-in keyboard and touch controls were not detected.")
    for failure in failures:
        print(failure)
    return int(bool(failures))


def check_connections(*, startup):
    policy = UsbPolicy()
    if not policy.state.is_file():
        return
    try:
        devices = detect_input(settle=startup)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        devices = []
    policy.check_input(devices, startup=startup, needs_usb=needs_usb)


def run():
    if sys.argv[1:] == ["--release"]:
        UsbPolicy().enable()
        AvahiPolicy().release()
    elif sys.argv[1:] == ["--check"]:
        check_connections(startup=False)
    elif not sys.argv[1:]:
        check_connections(startup=True)
        return main()
    else:
        raise ValueError("Unknown USB safety operation")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_locked(run))
