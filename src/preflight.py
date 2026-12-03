"""Read-only preflight. No command in this module changes system state."""
from discovery import run, CANDIDATES, power_profiles

PROPERTIES = ("LoadState", "ActiveState", "UnitFileState", "CanStart", "CanStop",
              "Requires", "RequiredBy", "Wants", "WantedBy", "TriggeredBy",
              "PartOf", "ConsistsOf", "BindsTo", "BoundBy", "Conflicts")

GROUPS = {
    "cups.service": ("cups.service", "cups.socket", "cups.path"),
    "avahi-daemon.service": ("avahi-daemon.service", "avahi-daemon.socket"),
}

def inspect(unit):
    result = run("systemctl", "show", "--property=" + ",".join(PROPERTIES), unit)
    props = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if result.returncode or props.get("LoadState") != "loaded":
        raise ValueError("Cannot inspect loaded unit: " + unit)
    return props

def preview(profile, reader=inspect, available=None):
    """Return requested states and blockers; never generate executable commands."""
    issues = []
    rows = {}
    desired = profile.get("services", {})
    if not isinstance(desired, dict):
        raise ValueError("Invalid service settings")
    if profile.get("power") not in (power_profiles() if available is None else available):
        issues.append("Unavailable power profile")
    for unit, state in desired.items():
        if unit not in CANDIDATES or type(state) is not bool:
            issues.append("Unsupported service setting: " + str(unit))
            continue
        for member in GROUPS.get(unit, (unit,)):
            try:
                props = reader(member)
                rows[member] = {"current": props.get("ActiveState"), "desired": state}
                if props.get("CanStart" if state else "CanStop") != "yes":
                    issues.append("Operation not supported: " + member)
                if props.get("ActiveState") not in ("active", "inactive"):
                    issues.append("Unstable unit state: " + member)
                if not state:
                    group = set(GROUPS.get(unit, (unit,)))
                    for key in ("RequiredBy", "BoundBy", "ConsistsOf", "TriggeredBy"):
                        for dep in props.get(key, "").split():
                            if dep not in group and desired.get(dep) is not False:
                                issues.append("Review " + key + ": " + member + " / " + dep)
                    for dep in props.get("WantedBy", "").split():
                        if not dep.endswith(".target") and desired.get(dep) is not False:
                            issues.append("Review dependent unit: " + dep)
                else:
                    for dep in props.get("Requires", "").split():
                        if desired.get(dep) is False:
                            issues.append("Conflicting requirement: " + dep)
            except (ValueError, RuntimeError, OSError) as exc:
                issues.append(str(exc))
    if desired.get("cups.service") is False and desired.get("cups-browsed.service") is True:
        issues.append("Printer discovery requires CUPS")
    if desired.get("avahi-daemon.service") is False and desired.get("cups-browsed.service") is True:
        issues.append("Printer discovery uses Avahi")
    return rows, sorted(set(issues))
