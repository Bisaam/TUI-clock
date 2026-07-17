#!/bin/sh
# ---------------------------------------------------------------------------
#  Build the macOS app bundle (dist/TUI-CLOCK.app) and a distributable zip
#  (dist/TUI-CLOCK-macos.zip).  Run this ON a Mac.
#
#  Note: if the project lives on an exFAT/FAT drive, a Python venv often can't
#  be created there (a corrupt .pth breaks it) and exFAT drops Unix exec bits.
#  So this script builds in a temp dir and copies the result back. Always ship
#  the .zip -- unzipping restores the executable bit that exFAT cannot keep.
# ---------------------------------------------------------------------------
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d /tmp/tuiclock-mac.XXXXXX)"
echo ">> project : $HERE"
echo ">> workdir : $WORK"

# 1. Fresh venv on the LOCAL disk + deps (PyQt6, psutil, PyInstaller).
python3 -m venv "$WORK/venv"
"$WORK/venv/bin/python" -m pip install --upgrade pip -q
"$WORK/venv/bin/python" -m pip install -q "PyQt6>=6.6" "psutil>=5.9" pyinstaller

# 2. Build the .app (onedir) from the spec.
"$WORK/venv/bin/pyinstaller" --noconfirm --clean \
  --distpath "$WORK/dist" --workpath "$WORK/build" \
  "$HERE/TUI-CLOCK-mac.spec"

# 3. Ad-hoc code-sign so Gatekeeper lets it launch (right-click > Open on
#    first run; it is not notarized).
codesign --force --deep --sign - "$WORK/dist/TUI-CLOCK.app"

# 4. Zip (preserves exec bits) + copy both into the project dist/.
mkdir -p "$HERE/dist"
( cd "$WORK/dist" && ditto -c -k --sequesterRsrc --keepParent \
    "TUI-CLOCK.app" "$HERE/dist/TUI-CLOCK-macos.zip" )
ditto "$WORK/dist/TUI-CLOCK.app" "$HERE/dist/TUI-CLOCK.app"
dot_clean "$HERE/dist" 2>/dev/null || true

echo
echo "Done:"
echo "  $HERE/dist/TUI-CLOCK-macos.zip   <- distribute this"
echo "  $HERE/dist/TUI-CLOCK.app"
rm -rf "$WORK"
