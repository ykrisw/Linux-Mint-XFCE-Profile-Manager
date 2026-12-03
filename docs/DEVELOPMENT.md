# Development preview

This is a read-only system discovery and local profile editor prototype, not a release.
On Linux Mint 22.3 XFCE with Python 3 and GTK 3 PyGObject already available, run from the repository root:

    python3 src/main.py

Run local storage tests:

    python3 -m unittest discover -s tests

No system service or power setting is modified. Activation is deliberately disabled.
The candidate service list is for discovery testing only, not a validated write allowlist.
Known gaps: automatic refresh, full draft handling, deletion, menu integration, tray,
interface autostart, persistent activation, privileged transaction/rollback, and DEB
packaging. Theme overrides and power discovery require testing on Mint.
Do not install dependencies or deploy this preview to production without approval.
