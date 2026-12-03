"""Verified printing pilot; runtime changes only."""
import subprocess
import re
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from avahi_policy import AVAHI, AVAHI_UNITS, UNBLOCKED_INACTIVE, AvahiPolicy, reload_systemd
from discovery import CANDIDATES
from power_backend import PowerBackend
from discovery import power_profiles
from input_safety import InputSafetyError, confirm_alternatives, devices_from_udev, require_alternatives
from transaction import Change, apply
from usb_policy import USB, UsbInputSafetyError, UsbPolicy, require_usb_alternatives
CUPS = "cups.service"
BROWSED = "cups-browsed.service"
GROUP = (CUPS, "cups.socket", "cups.path")
SPECIAL = frozenset({'wifi-radio','bluetooth-radio','lan-connection',USB})
DEVICE_BACKED = frozenset({"iio-sensor-proxy.service", "ipp-usb.service", "usbmuxd.service"})
STOP_RELATIONSHIPS = ("RequiredBy", "WantedBy", "BoundBy", "ConsistsOf", "TriggeredBy", "PropagatesStopTo")
# Catalog keys are fixed; templates and arbitrary units are never accepted.
PILOT = frozenset(CANDIDATES)
GROUPS = {CUPS: GROUP, AVAHI: AVAHI_UNITS,
          'pcscd.service': ('pcscd.service','pcscd.socket'), 'gpsd.service': ('gpsd.service','gpsd.socket'),
          'docker.service': ('docker.service','docker.socket')}
def members(key):
    return GROUPS.get(key,(key,))
def cmd(*args, timeout=30):
    r = subprocess.run(args,capture_output=True,text=True,timeout=timeout,env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8'})
    if r.returncode: raise RuntimeError(r.stderr.strip() or 'Operation refused')
    return r.stdout.strip()
def nm(*args): return cmd('/usr/bin/nmcli','--wait','15',*args)
def lan_state(device, uuid=None):
    # Numeric NetworkManager states are independent of translated state names.
    raw = nm('-g','GENERAL.STATE','device','show',device).split()
    if not raw or not raw[0].isdigit():
        raise RuntimeError('Cannot read Ethernet device state: ' + device)
    state = int(raw[0])
    if state == 100:
        if uuid is not None:
            active=nm('-t','-e','no','-f','UUID,DEVICE','connection','show','--active').splitlines()
            if uuid+':'+device not in active:
                raise RuntimeError('Active Ethernet connection does not match the saved profile')
        return 'connected'
    if state in (20, 30):
        return 'disconnected'
    raise RuntimeError('Ethernet device is unmanaged or changing state: ' + device)

def lan_device():
    # Identify hardware separately from connection state, and retain the saved UUID.
    # A disconnected/unavailable device can still be selected for reconnection.
    devices=[]
    for line in nm('-t','-e','no','-f','DEVICE,TYPE,STATE','device','status').splitlines():
        parts=line.split(':',2)
        if len(parts)==3 and parts[1]=='ethernet' and parts[2] not in ('unmanaged','unknown') and re.fullmatch(r'[A-Za-z0-9_.-]+',parts[0]) and not parts[0].startswith('-'):
            devices.append(parts[0])
    profiles=[line.split(':',1)[0] for line in nm('-t','-f','UUID,TYPE','connection','show').splitlines() if line.endswith(':802-3-ethernet') or line.endswith(':ethernet')]
    if len(profiles)!=1 or not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',profiles[0]):
        raise RuntimeError('LAN requires one existing Ethernet profile')
    uuid=profiles[0]
    binding=nm('-g','connection.interface-name','connection','show','uuid',uuid)
    if binding and binding!='--':
        devices=[device for device in devices if device==binding]
    if len(devices)!=1:
        raise RuntimeError('LAN requires one unambiguous managed Ethernet device')
    device=devices[0]
    state=lan_state(device,uuid)
    return device,state,uuid

def bt_state():
    radios=[x for x in Path('/sys/class/rfkill').glob('rfkill*') if (x/'type').read_text().strip()=='bluetooth']
    if not radios or any((x/'hard').read_text().strip()!='0' for x in radios): raise RuntimeError('Bluetooth radio unavailable or hard blocked')
    states={(x/'soft').read_text().strip() for x in radios}
    if states=={'0'}: return 'active'
    if states=={'1'}: return 'inactive'
    raise RuntimeError('Mixed Bluetooth radio state')
def radio_read(key, lan=None):
    if key=='bluetooth-radio':
        if not Path('/usr/sbin/rfkill').is_file(): raise RuntimeError('rfkill unavailable')
        return bt_state()
    if key=='lan-connection': return 'active' if (lan_state(lan[0],lan[2]) if lan else lan_device()[1])=='connected' else 'inactive'
    if not any(line.endswith(':wifi') for line in nm('-t','-f','DEVICE,TYPE','device','status').splitlines()): raise RuntimeError('No Wi-Fi device')
    value=nm('radio','wifi')
    if value not in ('enabled','disabled'): raise RuntimeError('Wi-Fi unavailable')
    return 'active' if value=='enabled' else 'inactive'
def radio_write(key,value,lan=None):
    on=value=='active'
    if key=='wifi-radio': nm('radio','wifi','on' if on else 'off')
    elif key=='bluetooth-radio': cmd('/usr/sbin/rfkill','unblock' if on else 'block','bluetooth')
    elif key=='lan-connection':
        device,_,uuid=lan or lan_device()
        if on: nm('connection','up','uuid',uuid,'ifname',device)
        else: nm('device','disconnect',device)
    else: raise ValueError('Unsupported radio')

class MissingUnit(RuntimeError):
    pass

class UnitInTransition(RuntimeError):
    pass

class UnitJobCancelled(RuntimeError):
    pass

class StartUnavailable(RuntimeError):
    def __init__(self, reason, message):
        self.reason = reason
        super().__init__(message)

@dataclass
class ProfilePlan:
    changes: list[Change]
    skipped: dict[str, str]

UNIT_PROPERTIES = "Id,Names,LoadState,ActiveState,Type,CanStart,CanStop,Requires,Wants,Requisite,BindsTo,RequiredBy,WantedBy,BoundBy,ConsistsOf,TriggeredBy,After,Conflicts,ConflictedBy,PropagatesStopTo"


def query_units(units):
    return subprocess.run(
        ["/usr/bin/systemctl", "show", f"--property={UNIT_PROPERTIES}", "--", *units],
        capture_output=True, text=True, timeout=10,
    )


def unit_properties(text):
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def checked_unit(unit, props):
    if props.get("LoadState") == "not-found":
        raise MissingUnit("Unit not installed: " + unit)
    owned_mask = unit in AVAHI_UNITS and props.get("LoadState") == "masked" and AvahiPolicy().owned(unit)
    if props.get("LoadState") != "loaded" and not owned_mask:
        raise RuntimeError("Cannot inspect: " + unit)
    return props


def read_unit(unit):
    result = query_units((unit,))
    properties = checked_unit(unit, unit_properties(result.stdout))
    if result.returncode:
        raise RuntimeError("Cannot inspect: " + unit)
    return properties


def read_unit_batch(units):
    if not units:
        return {}
    result = query_units(sorted(units))
    batch = {}
    for section in result.stdout.split("\n\n"):
        props = unit_properties(section)
        names = set(props.get("Names", "").split())
        if props.get("Id"):
            names.add(props["Id"])
        for name in names:
            batch[name] = props
    if not batch and result.returncode:
        raise RuntimeError(result.stderr.strip() or "Cannot inspect system services")
    return batch


def require_supported_device(unit):
    properties = cmd("/usr/bin/udevadm", "info", "--export-db", timeout=5)
    for line in properties.splitlines():
        name, _, value = line.partition("=")
        if unit == "iio-sensor-proxy.service":
            if name == "E: IIO_SENSOR_PROXY_TYPE" and value.strip():
                return
        elif name == "E: SYSTEMD_WANTS" and unit in value.split():
            return
        elif unit == "ipp-usb.service" and name == "E: ID_USB_INTERFACES" and ":070104:" in value:
            return
    raise StartUnavailable("no-device", "No supported device detected by udev: " + unit)

def require_start_conditions(unit):
    if unit in DEVICE_BACKED:
        require_supported_device(unit)
    try:
        cmd("/usr/bin/systemd-analyze", "--system", f"--unit={unit}", "condition", timeout=5)
    except RuntimeError as exc:
        message = f"Start conditions or assertions failed: {unit}\n{exc}"
        if {"Conditions failed.", "Asserts failed."}.intersection(str(exc).splitlines()):
            raise StartUnavailable("start-conditions", message) from exc
        raise RuntimeError(message) from exc

class ServiceBackend(PowerBackend):
    def __init__(self, on_input_check=None):
        self.on_input_check = on_input_check or (lambda _transport: None)
        self.lan = None
        self.stop_targets = frozenset()
        self.input_confirmation = None
        self.usb = UsbPolicy()
        self.usb_confirmation = None
        self.usb_blocked_transports = {"usb"}

    def apply_changes(self, changes):
        previous_targets = self.stop_targets
        self.stop_targets = frozenset(
            unit for change in changes
            if change.value == "inactive" and change.key not in SPECIAL
            for unit in members(change.key)
        )
        try:
            off = {change.key for change in changes if change.value == "inactive"}
            if USB in off and self.usb.read() == "active":
                if "bluetooth-radio" in off:
                    self.usb_blocked_transports = {"usb", "bluetooth"}
                devices = self.usb_input_devices()
                candidates = require_usb_alternatives(devices, self.usb_blocked_transports)
                try:
                    transport = "usb-and-bluetooth" if "bluetooth" in self.usb_blocked_transports else "usb"
                    self.usb_confirmation = confirm_alternatives(
                        devices, candidates, blocked=self.usb_blocked_transports,
                        ready=lambda: self.on_input_check(transport),
                    )
                except InputSafetyError as exc:
                    raise UsbInputSafetyError(exc.roles) from exc
            if any(change.key == "bluetooth-radio" and change.value == "inactive" for change in changes):
                if self.read("bluetooth-radio") == "active":
                    devices = self.input_devices()
                    candidates = require_alternatives(devices)
                    if "bluetooth" in self.usb_blocked_transports and self.usb_confirmation is not None:
                        self.input_confirmation = self.usb_confirmation
                    elif any(device.bus in {"bluetooth", "unknown"} for device in devices):
                        self.input_confirmation = confirm_alternatives(
                            devices, candidates, ready=lambda: self.on_input_check("bluetooth"),
                        )
            return apply(changes, self)
        finally:
            self.stop_targets = previous_targets
            self.input_confirmation = None
            self.usb_confirmation = None
            self.usb_blocked_transports = {"usb"}

    def usb_input_devices(self):
        try:
            return self.input_devices()
        except InputSafetyError as exc:
            raise UsbInputSafetyError(exc.roles) from exc

    def input_devices(self):
        try:
            return devices_from_udev(cmd("/usr/bin/udevadm", "info", "--export-db", timeout=5))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            raise InputSafetyError() from exc

    def lan_target(self):
        if self.lan is None:
            self.lan = lan_device()
        return self.lan
    def reconciles_service_state(self, key):
        return key in PILOT and key not in SPECIAL and key != AVAHI

    def read(self, key):
        if key == "power":
            return super().read(key)
        if key not in PILOT:
            raise ValueError("Unsupported service")
        if key == USB:
            return self.usb.read()
        if key in SPECIAL: return radio_read(key, self.lan_target() if key=="lan-connection" else None)
        return self.read_service_state(key, read_unit)

    def read_many(self, keys):
        units = {unit for key in keys if key in PILOT and key not in SPECIAL for unit in members(key)}
        batch = read_unit_batch(units)
        return {
            key: self.read_service_state(key, lambda unit: checked_unit(unit, batch.get(unit, {})))
            if key in PILOT and key not in SPECIAL else self.read(key)
            for key in keys
        }

    def read_service_state(self, key, inspect):
        states = {inspect(unit).get("ActiveState") for unit in members(key)}
        if states.intersection({"activating", "deactivating", "reloading", "refreshing"}):
            raise UnitInTransition("Unstable service state: " + key)
        if not states <= {"active", "inactive"}:
            raise RuntimeError("Unstable service state: " + key)
        if len(states) != 1:
            return "mixed"
        state = states.pop()
        if key == AVAHI and state == "inactive" and not all(AvahiPolicy().owned(unit) for unit in AVAHI_UNITS):
            return UNBLOCKED_INACTIVE
        return state

    def read_stable(self, key):
        deadline = monotonic() + 4
        while True:
            try:
                return self.read(key)
            except UnitInTransition:
                if monotonic() >= deadline:
                    raise
                sleep(0.2)

    def unavailable_reason(self, key, desired):
        if key == USB:
            return None if self.usb.available() else "usb-not-supported"
        # A connectivity failure must remain visible to the caller.
        if key in SPECIAL:
            return None
        units = {}
        missing = []
        for unit in members(key):
            try:
                units[unit] = read_unit(unit)
            except MissingUnit as exc:
                missing.append(exc)
        if not units:
            return "not-installed"
        if missing:
            raise missing[0]
        if desired == "active" and all(props.get("ActiveState") == "inactive" for props in units.values()):
            for unit, props in units.items():
                if props.get("LoadState") == "masked":
                    continue  # Validate start conditions after removing the app-owned mask.
                try:
                    require_start_conditions(unit)
                except StartUnavailable as exc:
                    return exc.reason
        return None

    def validate(self, key, value, planned=None):
        if key not in PILOT or value not in ("active", "inactive"):
            raise ValueError("Unsupported service operation")
        if key == USB:
            bluetooth_off = (planned or {}).get("bluetooth-radio") == "inactive"
            if value == "inactive" and (bluetooth_off or self.usb.read() == "active"):
                blocked = {"usb", "bluetooth"} if bluetooth_off else {"usb"}
                require_usb_alternatives(self.usb_input_devices(), blocked)
            return
        if key in SPECIAL:
            state = self.read(key)
            if key == "bluetooth-radio" and value == "inactive" and state != value:
                require_alternatives(self.input_devices())
            return
        if key == AVAHI and value == "inactive":
            AvahiPolicy().check_destinations()
        planned = planned or {}
        group = set(members(key))
        for unit in members(key):
            props = read_unit(unit)
            if props.get("ActiveState") not in ("active", "inactive"):
                raise RuntimeError("Unstable service state: " + unit)
            if props.get("ActiveState") == value or props.get("LoadState") == "masked":
                continue
            if props.get("CanStart" if value == "active" else "CanStop") != "yes":
                raise RuntimeError("Service operation unavailable: " + unit)
            if value == "active":
                for field in ("Requires", "Wants", "Requisite", "BindsTo"):
                    for dep in props.get(field, "").split():
                        if planned.get(dep) == "inactive":
                            raise RuntimeError("Dependency scheduled off: " + dep)
                        if dep in group or planned.get(dep) == "active":
                            continue
                        try:
                            dependency = read_unit(dep)
                        except MissingUnit:
                            # Wants is a weak dependency; an absent optional unit
                            # (e.g. tmp.mount for PrivateTmp) does not block start.
                            if field == "Wants":
                                continue
                            raise
                        # systemd can run this optional hardware wait when BRLTTY starts.
                        if (
                            unit == "brltty.service"
                            and field == "Wants"
                            and dep == "systemd-udev-settle.service"
                            and dependency.get("Type") == "oneshot"
                            and dependency.get("ActiveState") == "inactive"
                        ):
                            continue
                        if dependency.get("ActiveState") != "active":
                            raise RuntimeError("Dependency not active: " + dep)
                for field in ("Conflicts", "ConflictedBy"):
                    for dep in props.get(field, "").split():
                        if dep == "shutdown.target":
                            continue
                        try:
                            conflict = read_unit(dep)
                        except MissingUnit:
                            continue
                        if conflict.get("ActiveState") != "inactive":
                            raise RuntimeError("Conflicting unit: " + dep)
                require_start_conditions(unit)
            else:
                for field in STOP_RELATIONSHIPS:
                    for dep in props.get(field, "").split():
                        if dep in group:
                            continue
                        if field == "WantedBy" and dep in ("multi-user.target", "printer.target", "sockets.target", "paths.target", "timers.target", "graphical.target"):
                            continue
                        if planned.get(dep) == "inactive" or (dep == BROWSED and key == CUPS and self.read(dep) == "inactive"):
                            continue
                        if dep in self.stop_targets and read_unit(dep).get("ActiveState") == "inactive":
                            continue
                        raise RuntimeError("Dependent unit requires review: " + dep)
    def change_units(self, action, units, *, job_mode="fail"):
        result = subprocess.run(
            ["/usr/bin/systemctl", "--no-ask-password", f"--job-mode={job_mode}", action, "--", *units],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode:
            error = result.stderr.strip()
            cancelled = {f"Job for {unit} canceled." for unit in units}
            if error and set(error.splitlines()) <= cancelled:
                raise UnitJobCancelled(error)
            raise RuntimeError(error or "Service operation refused")

    def stop_avahi(self, *, restore_unblocked=False):
        policy = AvahiPolicy()
        added = policy.install()
        try:
            reload_systemd()
            for unit in AVAHI_UNITS:
                if read_unit(unit).get("LoadState") != "masked":
                    raise RuntimeError("Avahi block is not effective: " + unit)
            daemon, socket = AVAHI_UNITS
            self.change_units("stop", (socket, daemon), job_mode="replace")
        except Exception:
            if policy.remove(added):
                reload_systemd()
            raise
        if restore_unblocked and policy.remove():
            reload_systemd()

    def start_avahi(self):
        policy = AvahiPolicy()
        removed = policy.remove()
        try:
            if removed:
                reload_systemd()
            self.validate(AVAHI, "active")
            self.change_units("start", AVAHI_UNITS)
        except Exception:
            if removed:
                self.stop_avahi()
            raise

    def write(self, key, value):
        if key == "power":
            return super().write(key, value)
        if key == AVAHI and value == UNBLOCKED_INACTIVE:
            return self.stop_avahi(restore_unblocked=True)
        self.validate(key, value)
        if key == "bluetooth-radio" and value == "inactive" and self.read(key) == "active":
            devices = self.input_devices()
            if any(device.bus in {"bluetooth", "unknown"} for device in devices):
                require_alternatives(devices, verified=self.input_confirmation or {})
        if key == USB:
            if value == "active":
                return self.usb.enable()
            require_usb_alternatives(self.usb_input_devices(), self.usb_blocked_transports, self.usb_confirmation or {})
            return self.usb.disable()
        if key in SPECIAL: return radio_write(key,value,self.lan_target() if key=="lan-connection" else None)
        if key == AVAHI:
            return self.stop_avahi() if value == "inactive" else self.start_avahi()
        self.change_units("start" if value == "active" else "stop", members(key))
def supported(profile):
    services = profile.get("services")
    return isinstance(services, dict) and all(k in PILOT and type(v) is bool for k,v in services.items())
def prepare_activation(profile, backend, *, skip_unavailable=False):
    if not supported(profile):
        raise ValueError("Profile contains services outside the pilot")
    if profile.get("power") not in power_profiles():
        raise ValueError("Unavailable power profile")
    desired = {key: "active" if value else "inactive" for key,value in profile["services"].items()}
    skipped = {}
    if skip_unavailable:
        for key, value in desired.items():
            reason = backend.unavailable_reason(key, value)
            if reason is not None:
                skipped[key] = reason
        for key in skipped:
            del desired[key]
    if desired.get(CUPS) == "inactive":
        discovery_on = desired.get(BROWSED) == "active"
        if BROWSED not in desired and skipped.get(BROWSED) != "not-installed":
            try:
                discovery_on = backend.read(BROWSED) != "inactive"
            except MissingUnit:
                if not skip_unavailable:
                    raise
        if discovery_on:
            raise ValueError("Switch off printer discovery explicitly before stopping CUPS")
    for key in desired:
        if backend.read(key) == "mixed":
            raise RuntimeError("Mixed service state; refusing group operation: " + key)
    # Stop dependents before requirements, start requirements before dependents.
    planned = dict(desired)
    for key,value in desired.items():
        if key not in SPECIAL:
            for unit in members(key): planned[unit]=value
    order=[]
    for value in ('inactive','active'):
        pending=[k for k,v in desired.items() if v==value and k not in SPECIAL]
        dependencies={k:set() for k in pending}
        for k in pending:
            for unit in members(k):
                props=read_unit(unit) if isinstance(backend,ServiceBackend) else {}
                req=set(' '.join(props.get(field,'') for field in ('Requires','Wants','Requisite','BindsTo','After')).split())
                for other in pending:
                    if other!=k and req.intersection(members(other)):
                        if value=='active': dependencies[k].add(other)
                        else: dependencies[other].add(k)
        if CUPS in pending and BROWSED in pending:
            dependencies[BROWSED if value=='active' else CUPS].add(CUPS if value=='active' else BROWSED)
        while pending:
            ready=next((k for k in pending if not dependencies[k].intersection(pending)),None)
            if ready is None: raise RuntimeError('Cyclic service dependencies')
            order.append(ready); pending.remove(ready)
    order += [k for k in desired if k in SPECIAL and k != USB and desired[k]=="active"]
    changes = [Change(key, desired[key]) for key in order]
    for change in changes:
        backend.validate(change.key, change.value, planned)
    changes.append(Change("power", profile["power"]))
    for key in desired:
        if key in SPECIAL and key != USB and desired[key]=="inactive":
            backend.validate(key, desired[key], planned)
            changes.append(Change(key, desired[key]))
    if USB in desired:
        backend.validate(USB, desired[USB], planned)
        changes.append(Change(USB, desired[USB]))
    return ProfilePlan(changes, skipped)

def plan(profile, backend):
    return prepare_activation(profile, backend).changes

def activate(profile, backend=None, *, skip_unavailable=False):
    backend = backend or ServiceBackend()
    result = prepare_activation(profile, backend, skip_unavailable=skip_unavailable)
    previous = backend.apply_changes(result.changes) if isinstance(backend, ServiceBackend) else apply(result.changes, backend)
    return result.skipped if skip_unavailable else previous

def available_services():
    result = {}
    backend = ServiceBackend()
    units = {unit for key in CANDIDATES if key not in SPECIAL for unit in members(key)}
    batch = read_unit_batch(units)
    for key in CANDIDATES:
        try:
            if key == USB and not backend.usb.available():
                if backend.usb.controllers():
                    result[key] = "unsupported"
                continue
            if key in SPECIAL:
                state = backend.read(key)
            else:
                units = {unit: checked_unit(unit, batch.get(unit, {})) for unit in members(key)}
                if any(
                    props.get("LoadState") != "masked"
                    and (props.get("CanStart") != "yes" or props.get("CanStop") != "yes")
                    for props in units.values()
                ):
                    continue
                states = {props.get("ActiveState") for props in units.values()}
                if len(states) != 1:
                    continue
                state = states.pop()
                if state == "inactive":
                    for unit, props in units.items():
                        if props.get("LoadState") != "masked":
                            require_start_conditions(unit)
            if state in ("active", "inactive"):
                result[key] = state
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            continue
    return result
