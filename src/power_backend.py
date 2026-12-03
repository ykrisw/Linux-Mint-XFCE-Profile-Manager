"""Power-only backend; service writes are deliberately unsupported."""
from discovery import run, power_profiles

MODES = ("performance", "balanced", "power-saver")

class PowerBackend:
    def read(self, key):
        if key != "power":
            raise ValueError("Unsupported transaction key")
        result = run("powerprofilesctl", "get")
        value = result.stdout.strip()
        if result.returncode or value not in MODES:
            raise RuntimeError("Cannot read current power profile")
        return value

    def write(self, key, value):
        if key != "power" or value not in MODES or value not in power_profiles():
            raise ValueError("Unsupported power profile")
        # The existing daemon enforces its own D-Bus authorization.
        # Never run the GUI or repository Python code as root.
        result = run("powerprofilesctl", "set", value)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Power change refused")
