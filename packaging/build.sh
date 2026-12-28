#!/bin/sh
# Builds the package for this computer into dist/. Needs: pip install . pyinstaller
set -eu
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"
rm -rf dist build/openroast
"$PYTHON" -m PyInstaller --noconfirm --log-level WARN packaging/openroast.spec
name=$("$PYTHON" -c 'from openroast.updater import asset_name; print(asset_name())')
if [ "$(uname)" = Darwin ]; then
    app="dist/Seth's Openroast.app"
    "$app/Contents/MacOS/openroast" --self-test
    ditto -c -k --keepParent "$app" "dist/$name"
else
    dist/Openroast/openroast --self-test
    tar -C dist -czf "dist/$name" Openroast
fi
ls -lh "dist/$name"
