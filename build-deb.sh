#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
# Build the .deb package, with OpenRGB bundled:
#   ./build-deb.sh            -> dist/led-sync_<version>_amd64.deb
# The pinned OpenRGB AppImage (version and SHA-256 in ledsync/openrgb_runtime.py) is
# downloaded once into build/cache/, or taken from $OPENRGB_APPIMAGE if set.
set -e
umask 022
cd "$(dirname "$0")"

VERSION=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' ledsync/__init__.py)
[ -n "$VERSION" ] || { echo "VERSION not found in ledsync/__init__.py" >&2; exit 1; }
PKG=led-sync
ARCH=amd64
APP_ID=com.huypham.ledsync
HOMEPAGE=https://github.com/huysien/led-sync-linux
MAINTAINER="${DEBFULLNAME:-Huy Pham} <${DEBEMAIL:-10974153+huysien@users.noreply.github.com}>"

# ---- bundled OpenRGB (single source of truth: ledsync/openrgb_runtime.py)
pin() { sed -n "s/^$1 = '\(.*\)'$/\1/p" ledsync/openrgb_runtime.py; }
ORGB_VERSION=$(pin OPENRGB_VERSION)
ORGB_TAG=$(pin OPENRGB_TAG)
ORGB_NAME=$(pin APPIMAGE_NAME)
ORGB_SHA=$(pin APPIMAGE_SHA256)
[ -n "$ORGB_NAME" ] && [ -n "$ORGB_SHA" ] && [ -n "$ORGB_TAG" ] || { echo "OpenRGB pin not found" >&2; exit 1; }
ORGB_URL="https://codeberg.org/OpenRGB/OpenRGB/releases/download/$ORGB_TAG/$ORGB_NAME"

CACHE=build/cache
mkdir -p "$CACHE"
APPIMAGE="${OPENRGB_APPIMAGE:-$CACHE/$ORGB_NAME}"
if [ ! -f "$APPIMAGE" ]; then
    echo "Downloading $ORGB_URL"
    curl -fL --retry 3 -o "$APPIMAGE.part" "$ORGB_URL"
    mv "$APPIMAGE.part" "$APPIMAGE"
fi
echo "$ORGB_SHA  $APPIMAGE" | sha256sum -c --quiet - || { echo "OpenRGB checksum mismatch" >&2; exit 1; }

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

# ---- OpenRGB: unpacked (no FUSE / libfuse2 needed at runtime)
EXTRACT=build/openrgb-extract
rm -rf "$EXTRACT"
mkdir -p "$EXTRACT"
cp "$APPIMAGE" "$EXTRACT/OpenRGB.AppImage"
chmod +x "$EXTRACT/OpenRGB.AppImage"
(cd "$EXTRACT" && ./OpenRGB.AppImage --appimage-extract >/dev/null)
cp -a "$EXTRACT/squashfs-root" "$BUILD$LIB/openrgb"
chmod -R u+rwX,go+rX,go-w "$BUILD$LIB/openrgb"
[ -x "$BUILD$LIB/openrgb/AppRun" ] || { echo "OpenRGB AppRun missing after extraction" >&2; exit 1; }

# Device access for the logged-in user: the udev rules OpenRGB generates for itself.
# Own file name, so it never clashes with a distribution openrgb package.
d /usr/lib/udev/rules.d
QT_QPA_PLATFORM=offscreen "$BUILD$LIB/openrgb/AppRun" \
    --generate-udev-rules "$BUILD/usr/lib/udev/rules.d/60-led-sync-openrgb.rules" >/dev/null 2>&1 || true
grep -q uaccess "$BUILD/usr/lib/udev/rules.d/60-led-sync-openrgb.rules" \
    || { echo "OpenRGB did not generate udev rules" >&2; exit 1; }
chmod 0644 "$BUILD/usr/lib/udev/rules.d/60-led-sync-openrgb.rules"
# SMBus/I2C devices (RAM, motherboard, GPU) need i2c-dev (built in on some kernels).
d /usr/lib/modules-load.d
echo i2c-dev > "$BUILD/usr/lib/modules-load.d/led-sync-i2c-dev.conf"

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
led-sync: synchronized RGB lighting on Linux. Bundles OpenRGB $ORGB_VERSION.

  led-sync                  settings window (app menu: "LED Sync")
  led-sync --hidden         run in the tray only (started at login)
  led-sync --list           list devices and their built-in effects
  led-sync --setup-openrgb  disable OpenRGB's own drivers for natively driven hardware

The bundled OpenRGB is in $LIB/openrgb and is started as a server automatically.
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
 .
 This package also contains OpenRGB $ORGB_VERSION (in $LIB/openrgb), an independent
 program that LED Sync starts and talks to over a local network socket. It is
 distributed unmodified, under its own license (GPL-2.0; some files are
 GPL-2.0-or-later), together with the libraries the official OpenRGB AppImage
 ships (Qt, hidapi, libusb and others, under their own licenses). The
 corresponding OpenRGB source code is attached to every LED Sync release on
 $HOMEPAGE/releases and is available from
 https://codeberg.org/OpenRGB/OpenRGB/src/tag/$ORGB_TAG

Files: *
Copyright: 2026 Huy Pham
License: GPL-3.0+

Files: usr/lib/led-sync/openrgb/*
Copyright: OpenRGB contributors (https://openrgb.org)
License: GPL-2.0
 See /usr/share/common-licenses/GPL-2. Libraries bundled with OpenRGB keep
 their own licenses; see usr/lib/led-sync/openrgb/usr/share/doc where present.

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
Architecture: $ARCH
Maintainer: $MAINTAINER
Installed-Size: $SIZE
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0 (>= 4.14), gir1.2-adw-1 (>= 1.5), udev
Recommends: gnome-shell-ubuntu-extensions | gnome-shell-extension-appindicator
Section: utils
Homepage: $HOMEPAGE
Priority: optional
Description: Synchronized RGB lighting across all devices
 Renders one lighting effect and streams it to every selected device, so
 motherboard, RAM, GPU, fans and peripherals stay in step like vendor "Sync"
 modes. Devices that are not synced run their own built-in or software effect.
 Bundles OpenRGB $ORGB_VERSION for device support, plus native drivers for
 hardware OpenRGB cannot drive (Gigabyte RX 9070 XT GAMING OC, Keychron K6).
 GTK4 window and tray icon.
EOF

cat > "$BUILD/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    # Apply the bundled OpenRGB device-access rules and i2c-dev right away.
    udevadm control --reload-rules 2>/dev/null || true
    udevadm trigger --action=change 2>/dev/null || true
    modprobe i2c-dev 2>/dev/null || true
    update-desktop-database -q 2>/dev/null || true
fi
exit 0
EOF
cat > "$BUILD/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    udevadm control --reload-rules 2>/dev/null || true
    update-desktop-database -q 2>/dev/null || true
fi
exit 0
EOF
chmod 0755 "$BUILD/DEBIAN/postinst" "$BUILD/DEBIAN/postrm"

find "$BUILD" -name __pycache__ -prune -exec rm -rf {} +
mkdir -p dist
OUT="dist/${PKG}_${VERSION}_${ARCH}.deb"
dpkg-deb -Zxz --root-owner-group --build "$BUILD" "$OUT" >/dev/null
echo "Built $OUT"
