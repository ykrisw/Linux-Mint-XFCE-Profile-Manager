# Development preview

The development baseline was imported from the original Preview 4 installer
`Linux-Mint-XFCE-Profile-Manager_0.1.0-preview4_all.deb`.
Its Debian version is `0.1.0~preview4`, and its SHA-256 is
`fdb7cdb471da5da2a57d38038ec17fd31eed1b3d9da0d7f87483d595b2cc5837`.

From a clean checkout of the desired commit, build the DEB and run the
automated tests from the repository root:

```sh
./packaging/build-deb.sh /tmp/Linux-Mint-XFCE-Profile-Manager_0.1.0-preview11_all.deb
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
