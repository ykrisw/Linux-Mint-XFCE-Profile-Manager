# Development preview

The development baseline was imported from the original Preview 4 installer
`Linux-Mint-XFCE-Profile-Manager_0.1.0-preview4_all.deb`.
Its Debian version is `0.1.0~preview4`, and its SHA-256 is
`fdb7cdb471da5da2a57d38038ec17fd31eed1b3d9da0d7f87483d595b2cc5837`.

From a clean checkout of the desired commit, build the DEB and run the
automated tests from the repository root:

```sh
./packaging/build-deb.sh /tmp/Linux-Mint-XFCE-Profile-Manager_0.1.0-preview20_all.deb
python3 -B -m unittest discover -s tests
```

The builder uses `dpkg-deb` with root ownership in the archive and runs
without administrator rights. It uses the checked-out commit timestamp
(or an explicit `SOURCE_DATE_EPOCH`) for reproducible builds with the same
packaging tools. The original installer used different archive timestamps
and directory modes. Compare extracted file contents, file modes and
Debian package metadata when verifying the import. Record the source commit
and the built DEB's checksum together when handing off a build.

The tests use simulated backends. Real GTK, Polkit, NetworkManager and
systemd behaviour still requires local validation on Linux Mint XFCE.
See the packaged README for capabilities and limits. Preview 5 sends every
profile activation through the same PolicyKit helper and system-wide lock.

## USB startup recovery

The USB startup service runs before the display manager when the
root-controlled `/var/lib/linux-mint-xfce-profile-manager/usb-disabled-ports.json`
file exists. Its entries are arrays of the controller path relative to
`/sys/devices`, root hub speed, and root port number. The service only
re-enables listed ports. Missing or ambiguous port identities are reported to
the journal. If detection of built-in input fails, the service attempts recovery.
A built-in keyboard and a built-in touchpad or touchscreen must be detected
on each seat for recovery to be skipped.

The profile editor stores its controller-based policy separately in `usb-policy.json`.
Startup recovery does not replace the live input confirmation used before
disabling Bluetooth, and USB power switching depends on the hardware.

Preview 16 profiles can request blocking new USB connections through the
kernel's per-controller authorization default. Connected devices remain
authorized until unplugged, including mounted storage. The profile manager
does not change a controller that was already blocking connections. The boot
service reapplies the policy only when it detects built-in input. The safety
timer restores access when the necessary input disappears during use. Both
services use the same activation lock as the privileged profile helper.

Preview 17 blocks both Avahi units before stopping them. This prevents socket
and D-Bus activation from racing with the stop request. The Avahi block
persists across reboot and is removed when a profile explicitly enables
Avahi. Removing the application also removes its Avahi block. Existing
administrator-created masks and local unit replacements are kept.

Preview 18 saves all displayed settings that the application can manage,
including untouched switches. Explicit choices and saved values for
temporarily unavailable services are preserved. Old profiles retain their
stored fields until saved again. The profile check lists displayed controls
whose settings are not yet included in the selected profile.

Preview 19 accepts an ordinary systemd service reaching its exact target
state while earlier profile changes are applied. It keeps verification and
rollback, and still rejects unexpected drift. The GTK app batches catalog
and active-profile systemd queries and runs subsequent catalog discovery,
profile checks and activation outside the GTK main thread.

Preview 20 loads the service catalogue after opening the window. Selecting
a profile reuses the discovered entries and only updates changed controls.
The periodic scan continues to refresh current system state.
