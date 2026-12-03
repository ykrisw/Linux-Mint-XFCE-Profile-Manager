"""First service pilot: runtime start/stop only, no enable/disable or masking."""
import subprocess
from power_backend import PowerBackend
from preflight import inspect
from discovery import power_profiles
from transaction import Change, apply

PILOT = frozenset({"cups-browsed.service"})

def read_unit(unit):
    result = subprocess.run(
        ["/usr/bin/systemctl", "show", "--property=LoadState,ActiveState,CanStart,CanStop,Requires,Wants,Requisite,BindsTo,RequiredBy,WantedBy,BoundBy,ConsistsOf,TriggeredBy,Conflicts,ConflictedBy,PropagatesStopTo", unit],
        capture_output=True, text=True, timeout=10)
    props = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if result.returncode or props.get("LoadState") != "loaded":
        raise RuntimeError("Cannot inspect: " + unit)
    return props

class ServiceBackend(PowerBackend):
    def read(self, key):
        if key == "power":
            return super().read(key)
        if key not in PILOT:
            raise ValueError("Unsupported service")
        state = read_unit(key).get("ActiveState")
        if state not in ("active", "inactive"):
            raise RuntimeError("Unstable service state: " + key)
        return state

    def validate(self, key, value):
        if key not in PILOT or value not in ("active", "inactive"):
            raise ValueError("Unsupported service operation")
        props = read_unit(key)
        if props.get("ActiveState") not in ("active", "inactive"):
            raise RuntimeError("Unstable service state: " + key)
        if props.get("ActiveState") == value:
            return
        if props.get("CanStart" if value == "active" else "CanStop") != "yes":
            raise RuntimeError("Service operation unavailable: " + key)
        if value == "active":
            for field in ("Requires", "Wants", "Requisite", "BindsTo"):
                for dep in props.get(field, "").split():
                    if read_unit(dep).get("ActiveState") != "active":
                        raise RuntimeError("Dependency not active: " + dep)
            for field in ("Conflicts", "ConflictedBy"):
                for dep in props.get(field, "").split():
                    if dep == "shutdown.target":
                        continue
                    if read_unit(dep).get("ActiveState") != "inactive":
                        raise RuntimeError("Conflicting unit: " + dep)
        else:
            for field in ("RequiredBy", "WantedBy", "BoundBy", "ConsistsOf", "TriggeredBy", "PropagatesStopTo"):
                for dep in props.get(field, "").split():
                    if field == "WantedBy" and dep == "multi-user.target":
                        continue
                    raise RuntimeError("Dependent unit requires review: " + dep)

    def write(self, key, value):
        if key == "power":
            return super().write(key, value)
        self.validate(key, value)
        # systemd performs its own authorization. Do not elevate Python.
        result = subprocess.run(
            ["/usr/bin/systemctl", "--no-ask-password", "start" if value == "active" else "stop", key],
            capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Service operation refused")

def supported(profile):
    services = profile.get("services")
    return isinstance(services, dict) and all(k in PILOT and type(v) is bool for k,v in services.items())

def activate(profile, backend=None):
    if not supported(profile):
        raise ValueError("Profile contains services outside the pilot")
    if profile.get("power") not in power_profiles():
        raise ValueError("Unavailable power profile")
    backend = backend or ServiceBackend()
    changes = [Change(key, "active" if value else "inactive") for key,value in profile["services"].items()]
    for change in changes:
        backend.validate(change.key, change.value)
        # Also ensure the original state can be restored in principle.
        backend.read(change.key)
    changes.append(Change("power", profile["power"]))
    return apply(changes, backend)
