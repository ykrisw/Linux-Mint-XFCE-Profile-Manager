"""Guard input availability without recording input events."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
from selectors import DefaultSelector, EVENT_READ
from struct import Struct
from time import monotonic


BUS_NAMES = {
    "0003": "usb",
    "0005": "bluetooth",
    "0011": "internal",  # PS/2 / i8042
    "0018": "internal",  # I2C
    "001c": "internal",  # SPI
}
ROLES = frozenset({"keyboard", "pointer"})
INPUT_CHECK_PREFIX = "PROFILE_MANAGER_INPUT_READY:"
INPUT_EVENT = Struct("@llHHi")  # Linux evdev input_event


class InputSafetyError(RuntimeError):
    def __init__(self, roles=ROLES, restored=True):
        self.roles = tuple(sorted(roles))
        self.restored = restored
        super().__init__("Bluetooth cannot be turned off without a confirmed keyboard and pointer")


@dataclass(frozen=True)
class InputDevice:
    node: str
    path: str
    seat: str
    bus: str
    roles: frozenset[str]
    touch_control: bool = False


def devices_from_udev(text, root=Path("/sys/class/input")):
    devices = []
    for record in text.split("\n\n"):
        lines = record.splitlines()
        props = dict(line[3:].split("=", 1) for line in lines if line.startswith("E: ") and "=" in line)
        node = props.get("DEVNAME", "")
        if not re.fullmatch(r"/dev/input/event[0-9]+", node) or props.get("LIBINPUT_IGNORE_DEVICE") == "1":
            continue
        roles = set()
        if props.get("ID_INPUT_KEYBOARD") == "1":
            roles.add("keyboard")
        touch_control = any(props.get(key) == "1" for key in ("ID_INPUT_TOUCHPAD", "ID_INPUT_TOUCHSCREEN"))
        if touch_control or props.get("ID_INPUT_MOUSE") == "1":
            roles.add("pointer")
        if not roles:
            continue
        try:
            bus = (root / Path(node).name / "device/id/bustype").read_text().strip().lower()
            bus = BUS_NAMES.get(bus, "unknown")
        except OSError:
            bus = "unknown"
        path = props.get("DEVPATH") or next((line[3:] for line in lines if line.startswith("P: ")), "")
        devices.append(InputDevice(node, path, props.get("ID_SEAT") or "seat0", bus, frozenset(roles), touch_control))
    return devices


def require_alternatives(devices, blocked=frozenset({"bluetooth"}), verified=None):
    candidates = [
        device for device in devices
        if device.bus != "unknown" and device.bus not in blocked and device.path
    ]
    missing = set()
    for seat in {device.seat for device in devices} or {"seat0"}:
        available = set().union(*(
            device.roles if verified is None else verified.get(device, set())
            for device in candidates if device.seat == seat
        ))
        missing.update(ROLES - available)
    if missing:
        raise InputSafetyError(missing)
    return candidates


def confirm_alternatives(devices, candidates, timeout=12, *, blocked=frozenset({"bluetooth"}), ready=None):
    """Observe only that keys and pointer events arrive from independent devices."""
    deadline = monotonic() + timeout
    verified = {}
    with DefaultSelector() as selector:
        opened = []
        try:
            for device in candidates:
                try:
                    fd = os.open(device.node, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
                except OSError:
                    continue
                opened.append(fd)
                selector.register(fd, EVENT_READ, device)
            if selector.get_map() and ready is not None:
                ready()
            while selector.get_map() and monotonic() < deadline:
                for key, _ in selector.select(max(0, deadline - monotonic())):
                    try:
                        events = os.read(key.fd, INPUT_EVENT.size * 64)
                    except BlockingIOError:
                        continue
                    except OSError:
                        events = b""
                    if not events:
                        selector.unregister(key.fd)
                        continue
                    roles = verified.setdefault(key.data, set())
                    for _, _, kind, code, value in INPUT_EVENT.iter_unpack(events):
                        if "keyboard" in key.data.roles and kind == 1 and 0 < code < 0x100 and value == 1:
                            roles.add("keyboard")
                        pointer_press = kind == 1 and (0x110 <= code <= 0x11f or code == 0x14a) and value == 1
                        if "pointer" in key.data.roles and (kind in (2, 3) or pointer_press):
                            roles.add("pointer")
                try:
                    require_alternatives(devices, blocked=blocked, verified=verified)
                except InputSafetyError:
                    continue
                return verified
        finally:
            for fd in opened:
                os.close(fd)
    require_alternatives(devices, blocked=blocked, verified=verified)
    return verified
