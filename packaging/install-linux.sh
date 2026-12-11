#!/usr/bin/env bash
# Install a PyInstaller build for the current user (Linux).
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
binary="$root/dist/MessyFileOrganizer"

if [[ ! -f "$binary" ]]; then
    echo "Build first: pyinstaller packaging/messy-file-organizer.spec --noconfirm" >&2
    exit 1
fi

bin_dir="$HOME/.local/bin"
app_dir="$HOME/.local/share/applications"
icon_dir="$HOME/.local/share/icons/hicolor/256x256/apps"
mkdir -p "$bin_dir" "$app_dir" "$icon_dir"

install -m 755 "$binary" "$bin_dir/MessyFileOrganizer"
install -m 644 "$root/packaging/messy-file-organizer.desktop" "$app_dir/"
install -m 644 "$root/mfo.png" "$icon_dir/messy-file-organizer.png"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$app_dir"
fi

echo "Installed to $bin_dir/MessyFileOrganizer"
