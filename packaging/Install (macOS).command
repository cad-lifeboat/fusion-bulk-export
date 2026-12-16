#!/bin/bash
# Fusion Bulk Export installer for macOS: copies the FusionBulkExport folder that sits
# next to this file into Fusion's add-ins folder. Nothing else is changed.
set -u

finish() {
    echo
    read -r -p "Press Return to close this window. " _ || true
    exit "$1"
}

here="$(cd "$(dirname "$0")" && pwd)" || finish 1
source_dir="$here/FusionBulkExport"
addins="${HOME:?}/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns"
staging=""

if [ ! -f "$source_dir/FusionBulkExport.manifest" ]; then
    echo "Cannot find the FusionBulkExport folder next to this installer."
    echo "Unzip the whole download first, then run this installer again from the unzipped folder."
    finish 1
fi

installed="$addins/FusionBulkExport"
backup="$addins/.FusionBulkExport-backup"
failed() {
    echo "Cannot install the add-in. Close Fusion, check that the add-ins folder is writable, and run this installer again."
    finish 1
}
mkdir -p "$addins" 2>/dev/null || failed
# Restore a copy moved aside before an interrupted activation.
if [ -e "$backup" ] || [ -L "$backup" ]; then
    if [ ! -e "$installed" ] && [ ! -L "$installed" ]; then
        mv "$backup" "$installed" || failed
    else
        rm -rf "$backup" || failed
    fi
fi
beat="$installed/autorun.alive"
if [ -f "$beat" ]; then
    modified=$(stat -f %m "$beat" 2>/dev/null) || modified=$(stat -c %Y "$beat" 2>/dev/null) || modified=0
    if [ $(($(date +%s) - modified)) -lt 30 ] && grep -Eq '"busy"[[:space:]]*:[[:space:]]*"[^"]+"' "$beat"; then
        echo "An export is running in Fusion; wait for it to finish before installing."
        finish 1
    fi
fi
staging="$(mktemp -d "$addins/.FusionBulkExport-installing.XXXXXX")" || failed
cp -R "$source_dir/." "$staging" || { rm -rf "$staging"; failed; }
if [ -e "$installed" ] || [ -L "$installed" ]; then
    mv "$installed" "$backup" || { rm -rf "$staging"; failed; }
fi
if ! mv "$staging" "$installed"; then
    if [ -e "$backup" ] || [ -L "$backup" ]; then mv "$backup" "$installed"; fi
    rm -rf "$staging"
    failed
fi
rm -rf "$backup" || true

echo "Installed. In Fusion press Shift+S and find FusionBulkExport in the list: type its name in Search, or check Add-ins under Type on the left. Check its Run on Startup box first, then switch Run on. The window closes when you switch it on; that is normal."
finish 0
