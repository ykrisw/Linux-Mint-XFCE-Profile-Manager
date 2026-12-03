"""Own only the Avahi masks installed by Profile Manager."""

import os
from pathlib import Path
import subprocess


AVAHI = "avahi-daemon.service"
AVAHI_UNITS = (AVAHI, "avahi-daemon.socket")
UNBLOCKED_INACTIVE = "unblocked-inactive"
UNIT_DIRECTORY = Path("/etc/systemd/system")


class AvahiPolicy:
    def __init__(self, directory=UNIT_DIRECTORY):
        self.directory = directory
        self.anchor = directory / ".linux-mint-xfce-profile-manager-avahi-mask"

    def owned(self, unit):
        path = self.directory / unit
        try:
            return (
                self.anchor.readlink() == Path("/dev/null")
                and path.readlink() == Path("/dev/null")
                and os.path.samestat(self.anchor.lstat(), path.lstat())
            )
        except OSError:
            return False

    def check_destinations(self):
        for unit in AVAHI_UNITS:
            if os.path.lexists(self.directory / unit) and not self.owned(unit):
                raise RuntimeError("Existing systemd configuration prevents blocking " + unit)

    def install(self):
        self.check_destinations()
        try:
            self.anchor.symlink_to("/dev/null")
        except FileExistsError:
            if not self.anchor.is_symlink() or self.anchor.readlink() != Path("/dev/null"):
                raise RuntimeError("Invalid Avahi mask ownership marker")
        added = []
        try:
            for unit in AVAHI_UNITS:
                if not self.owned(unit):
                    os.link(self.anchor, self.directory / unit, follow_symlinks=False)
                    added.append(unit)
        except OSError:
            self.remove(added)
            raise
        return added

    def remove(self, units=AVAHI_UNITS):
        removed = []
        for unit in units:
            if self.owned(unit):
                (self.directory / unit).unlink()
                removed.append(unit)
        return removed

    def release(self):
        removed = self.remove()
        if removed:
            reload_systemd()
        if self.anchor.is_symlink() and self.anchor.readlink() == Path("/dev/null"):
            self.anchor.unlink()


def reload_systemd():
    subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True, capture_output=True, text=True, timeout=30)
