#!/usr/bin/env bash
# Install Messy File Organizer for the current user (Linux).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Works from an extracted release tarball and from a repo checkout.
if [[ -f "$here/MessyFileOrganizer" ]]; then
    binary="$here/MessyFileOrganizer"
elif [[ -f "$here/../dist/MessyFileOrganizer" ]]; then
    binary="$here/../dist/MessyFileOrganizer"
else
    echo "Couldn't find MessyFileOrganizer. Build it first: pyinstaller packaging/messy-file-organizer.spec --noconfirm" >&2
    exit 1
fi

desktop="$here/messy-file-organizer.desktop"
[[ -f "$desktop" ]] || desktop="$here/../packaging/messy-file-organizer.desktop"
icon="$here/messy-file-organizer.png"
[[ -f "$icon" ]] || icon="$here/../mfo.png"

bin_dir="$HOME/.local/bin"
app_dir="$HOME/.local/share/applications"
icon_dir="$HOME/.local/share/icons/hicolor/256x256/apps"
mkdir -p "$bin_dir" "$app_dir" "$icon_dir"

install -m 755 "$binary" "$bin_dir/MessyFileOrganizer"
install -m 644 "$desktop" "$app_dir/"
install -m 644 "$icon" "$icon_dir/messy-file-organizer.png"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$app_dir"
fi

echo "Installed to $bin_dir/MessyFileOrganizer"
