"""First service pilot: runtime start/stop only, no enable/disable or masking."""
import subprocess
from power_backend import PowerBackend
from discovery import power_profiles
from transaction import Change, apply

CUPS = "cups.service"
BROWSED = "cups-browsed.service"
GROUP = (CUPS, "cups.socket", "cups.path")
PILOT = frozenset({BROWSED, CUPS})

def members(key):
    return GROUP if key == CUPS else (key,)

def read_unit(unit):
    result = subprocess.run(
        ["/usr/bin/systemctl", "show", "--property=LoadState,ActiveState,CanStart,CanStop,Requires,Wants,Requisite,BindsTo,RequiredBy,WantedBy,BoundBy,ConsistsOf,TriggeredBy,Conflicts,ConflictedBy,PropagatesStopTo", "--", unit],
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
        states = {read_unit(unit).get("ActiveState") for unit in members(key)}
        if not states <= {"active", "inactive"}:
            raise RuntimeError("Unstable service state: " + key)
        return next(iter(states)) if len(states) == 1 else "mixed"

    def validate(self, key, value, planned=None):
        if key not in PILOT or value not in ("active", "inactive"):
            raise ValueError("Unsupported service operation")
        planned = planned or {}
        group = set(members(key))
        for unit in members(key):
            props = read_unit(unit)
            if props.get("ActiveState") not in ("active", "inactive"):
                raise RuntimeError("Unstable service state: " + unit)
            if props.get("ActiveState") == value:
                continue
            if props.get("CanStart" if value == "active" else "CanStop") != "yes":
                raise RuntimeError("Service operation unavailable: " + unit)
            if value == "active":
                for field in ("Requires", "Wants", "Requisite", "BindsTo"):
                    for dep in props.get(field, "").split():
                        if dep in group:
                            continue
                        if planned.get(dep) == "active":
                            continue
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
                        if dep in group:
                            continue
                        if field == "WantedBy" and dep in ("multi-user.target", "printer.target", "sockets.target", "paths.target"):
                            continue
                        if dep == BROWSED and key == CUPS and (planned.get(dep) == "inactive" or self.read(dep) == "inactive"):
                            continue
                        raise RuntimeError("Dependent unit requires review: " + dep)

    def write(self, key, value):
        if key == "power":
            return super().write(key, value)
        self.validate(key, value)
        result = subprocess.run(
            ["/usr/bin/systemctl", "--no-ask-password", "--job-mode=fail", "start" if value == "active" else "stop", *members(key)],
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
    desired = {key: "active" if value else "inactive" for key,value in profile["services"].items()}
    if desired.get(CUPS) == "inactive":
        if desired.get(BROWSED) == "active" or (BROWSED not in desired and backend.read(BROWSED) != "inactive"):
            raise ValueError("Switch off printer discovery explicitly before stopping CUPS")
    if desired.get(BROWSED) == "active" and desired.get(CUPS) == "inactive":
        raise ValueError("Printer discovery requires CUPS")
    if CUPS in desired and backend.read(CUPS) == "mixed":
        raise RuntimeError("Mixed CUPS state; refusing group operation")
    order = ([BROWSED] if desired.get(BROWSED) == "inactive" else []) + ([CUPS] if CUPS in desired else []) + ([BROWSED] if desired.get(BROWSED) == "active" else [])
    planned = dict(desired)
    if CUPS in desired:
        planned.update({unit: desired[CUPS] for unit in GROUP})
    changes = [Change(key, desired[key]) for key in order]
    for change in changes:
        backend.validate(change.key, change.value, planned)
    changes.append(Change("power", profile["power"]))
    return apply(changes, backend)
