"""Read-only system discovery for the initial GTK prototype."""
import subprocess

# Candidates only: not a validated write allowlist.
CANDIDATES = {
    "cups.service": ("Drukowanie", "Printing"),
    "cups-browsed.service": ("Wykrywanie drukarek", "Printer discovery"),
    "bluetooth.service": ("Bluetooth", "Bluetooth"),
    "switcheroo-control.service": ("Przełączanie grafiki", "Graphics switching"),
    "avahi-daemon.service": ("Wykrywanie urządzeń sieciowych", "Network discovery"),
}

def run(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)

def discover():
    found = {}
    for unit in CANDIDATES:
        result = run("systemctl", "show", "--property=LoadState,ActiveState", unit)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or unit)
        props = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if props.get("LoadState") == "loaded":
            found[unit] = props.get("ActiveState", "unknown")
        elif props.get("LoadState") not in ("not-found", "masked"):
            raise RuntimeError("Unexpected unit state: " + unit)
    return found

def power_profiles():
    result = run("powerprofilesctl", "list")
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    available = {line.strip().lstrip("* ").rstrip(":") for line in result.stdout.splitlines()}
    return [p for p in ("performance", "balanced", "power-saver") if p in available]
