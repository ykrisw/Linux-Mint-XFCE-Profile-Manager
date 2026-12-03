#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    printf 'Usage: %s OUTPUT.deb\n' "$0" >&2
    exit 2
fi

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 1' HUP INT TERM
umask 022

cp -R "$root/packaging/DEBIAN" "$root/packaging/usr" "$stage/"
name=linux-mint-xfce-profile-manager
lib="$stage/usr/lib/$name"
install -d "$lib"
install -m 755 "$root/src/activate-helper" "$lib/"
install -m 644 "$root/src/"*.py "$lib/"
find "$stage" -type d -exec chmod 755 {} +
chmod 755 "$stage/usr/bin/$name"
find "$stage/DEBIAN" "$stage/usr/share" -type f -exec chmod 644 {} +
chmod 755 "$stage/DEBIAN/postinst" "$stage/DEBIAN/prerm"

# Set the archive and member timestamps from this source revision.
if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
    SOURCE_DATE_EPOCH=$(git -C "$root" log -1 --format=%ct)
fi
export SOURCE_DATE_EPOCH
find "$stage" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
dpkg-deb --root-owner-group --build "$stage" "$1"
