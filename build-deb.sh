#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
# Build a .deb package:   ./build-deb.sh        -> dist/led-sync_<version>_all.deb
set -e
umask 022
cd "$(dirname "$0")"

VERSION=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' ledsync/__init__.py)
[ -n "$VERSION" ] || { echo "VERSION not found in ledsync/__init__.py" >&2; exit 1; }
PKG=led-sync
APP_ID=com.huypham.ledsync
HOMEPAGE=https://github.com/huysien/led-sync-linux
MAINTAINER="${DEBFULLNAME:-Huy Pham} <${DEBEMAIL:-10974153+huysien@users.noreply.github.com}>"

BUILD=build/deb
rm -rf "$BUILD"
LIB=/usr/lib/$PKG

d() { mkdir -p "$BUILD$1"; }

# ---- program files
d "$LIB/ledsync/locales"
install -m 0644 ledsync/*.py ledsync/setup_root.sh "$BUILD$LIB/ledsync/"
install -m 0644 ledsync/locales/*.py "$BUILD$LIB/ledsync/locales/"
d /usr/bin
cat > "$BUILD/usr/bin/led-sync" <<EOF
#!/bin/sh
PYTHONPATH="$LIB\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m ledsync "\$@"
EOF
chmod 0755 "$BUILD/usr/bin/led-sync"

# ---- desktop integration (file name = application id, so GNOME groups the window)
d /usr/share/applications
cat > "$BUILD/usr/share/applications/$APP_ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LED Sync
Comment=Synchronize RGB lighting across all devices
Comment[vi]=Đồng bộ đèn RGB trên mọi thiết bị
Exec=led-sync
Icon=preferences-color
Categories=Utility;Settings;HardwareSettings;
Keywords=rgb;led;lighting;sync;openrgb;
Keywords[vi]=rgb;led;đèn;đồng bộ;openrgb;
StartupNotify=true
EOF
# Start hidden in the tray at login, for every user. Users can turn it off in
# GNOME Tweaks > Startup Applications, or by copying this file to
# ~/.config/autostart/ with Hidden=true.
d /etc/xdg/autostart
cat > "$BUILD/etc/xdg/autostart/$APP_ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LED Sync
Exec=led-sync --hidden
Icon=preferences-color
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF

# ---- docs
d /usr/share/doc/$PKG
cat > "$BUILD/usr/share/doc/$PKG/README" <<EOF
led-sync: synchronized RGB lighting on Linux, on top of the OpenRGB SDK server.

  led-sync                  settings window (app menu: "LED Sync")
  led-sync --hidden         run in the tray only (started at login)
  led-sync --list           list devices and their built-in effects
  led-sync --setup-openrgb  disable OpenRGB's own drivers for natively driven hardware

Needs an OpenRGB 1.1 server (LED Sync starts ~/Applications/openrgb/OpenRGB_1.1_x86_64.AppImage
with --server if none is running; the path can be changed in ~/.config/led-sync/config.json).
Configuration: ~/.config/led-sync/config.json
Documentation: $HOMEPAGE
EOF

cat > "$BUILD/usr/share/doc/$PKG/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: led-sync
Source: $HOMEPAGE
Comment: Unofficial; not affiliated with or endorsed by Gigabyte, Keychron,
 Logitech or the OpenRGB project. Product names are trademarks of their
 respective owners. Device protocols are taken from OpenRGB or were
 reverse-engineered; use is at your own risk.

Files: *
Copyright: 2026 Huy Pham
License: GPL-3.0+

License: GPL-3.0+
 This program is free software: you can redistribute it and/or modify
 it under the terms of the GNU General Public License as published by
 the Free Software Foundation, either version 3 of the License, or
 (at your option) any later version.
 .
 This program is distributed in the hope that it will be useful,
 but WITHOUT ANY WARRANTY; without even the implied warranty of
 MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 GNU General Public License for more details.
 .
 On Debian systems, the complete text of the GNU General Public
 License version 3 can be found in "/usr/share/common-licenses/GPL-3".
EOF

# ---- control + maintainer scripts
d /DEBIAN
SIZE=$(du -sk --exclude=DEBIAN "$BUILD" | cut -f1)
cat > "$BUILD/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: all
Maintainer: $MAINTAINER
Installed-Size: $SIZE
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0 (>= 4.14), gir1.2-adw-1 (>= 1.5)
Recommends: gnome-shell-ubuntu-extensions | gnome-shell-extension-appindicator
Section: utils
Homepage: $HOMEPAGE
Priority: optional
Description: Synchronized RGB lighting across all devices (OpenRGB front end)
 Renders one lighting effect and streams it to every selected device through
 the OpenRGB SDK, so motherboard, RAM, GPU, fans and peripherals stay in step
 like vendor "Sync" modes. Devices that are not synced run their own built-in
 or software effect. Includes native drivers for hardware OpenRGB 1.1 cannot
 drive (Gigabyte RX 9070 XT GAMING OC, Keychron K6), a GTK4 window and a tray
 icon. Requires an OpenRGB server.
EOF

cat > "$BUILD/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    update-desktop-database -q 2>/dev/null || true
fi
exit 0
EOF
cat > "$BUILD/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    update-desktop-database -q 2>/dev/null || true
fi
exit 0
EOF
chmod 0755 "$BUILD/DEBIAN/postinst" "$BUILD/DEBIAN/postrm"

find "$BUILD" -name __pycache__ -prune -exec rm -rf {} +
mkdir -p dist
OUT="dist/${PKG}_${VERSION}_all.deb"
dpkg-deb --root-owner-group --build "$BUILD" "$OUT" >/dev/null
echo "Built $OUT"
