#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
# Per-user install without a package:   ./install.sh   |   ./install.sh --uninstall
set -e
ROOT=$(dirname "$(readlink -f "$0")")
APP_ID=com.huypham.ledsync
BIN=~/.local/bin/led-sync
MENU=~/.local/share/applications/$APP_ID.desktop
AUTO=~/.config/autostart/$APP_ID.desktop

if [ "$1" = "--uninstall" ]; then
    rm -f "$BIN" "$MENU" "$AUTO"
    echo "Uninstalled. Settings in ~/.config/led-sync/ were kept."
    exit 0
fi

if dpkg -s led-sync >/dev/null 2>&1; then
    echo "The led-sync .deb package is installed; remove it first (sudo apt remove led-sync)." >&2
    exit 1
fi

mkdir -p ~/.local/bin ~/.local/share/applications ~/.config/autostart
ln -sf "$ROOT/bin/led-sync" "$BIN"

cat > "$MENU" <<DESK
[Desktop Entry]
Type=Application
Name=LED Sync
Comment=Synchronize RGB lighting across all devices
Comment[vi]=Đồng bộ đèn RGB trên mọi thiết bị
Exec=$BIN
Icon=preferences-color
Categories=Utility;Settings;HardwareSettings;
Keywords=rgb;led;lighting;sync;openrgb;
Keywords[vi]=rgb;led;đèn;đồng bộ;openrgb;
DESK

cat > "$AUTO" <<DESK
[Desktop Entry]
Type=Application
Name=LED Sync
Exec=$BIN --hidden
Icon=preferences-color
NoDisplay=true
X-GNOME-Autostart-enabled=true
DESK

# Entries from earlier versions of this script.
rm -f ~/.local/share/applications/led-sync.desktop ~/.config/autostart/led-sync.desktop \
      ~/.local/share/applications/io.ledsync.LedSync.desktop ~/.config/autostart/io.ledsync.LedSync.desktop

"$BIN" --setup-openrgb || true
echo "Installed. Start LED Sync from the app menu or run: led-sync"
