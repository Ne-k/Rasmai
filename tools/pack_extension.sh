#!/usr/bin/env bash
# Zip extension/ for the Chrome Web Store and addons.mozilla.org.
# The one manifest serves both browsers, so the two zips hold the same files.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
ext="$root/extension"
out="$root/dist"
version="$(sed -n 's/^ *"version": "\(.*\)",.*/\1/p' "$ext/manifest.json")"

# Git Bash has no zip, so Python packs it. On Windows a bare python3 can be the Microsoft Store's stand-in, which only prints a hint
for python in python3 python; do
  "$python" -c "" 2>/dev/null && break
done

mkdir -p "$out"
cd "$ext"
for browser in chrome firefox; do
  # manifest.json must sit at the zip root, and tests and dotfiles stay out
  "$python" - "../dist/aime-signin-helper-$version-$browser.zip" <<'PY'
import pathlib, sys, zipfile
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as pack:
    for path in sorted(pathlib.Path(".").rglob("*")):
        if path.is_file() and path.parts[0] != "test" and not any(part.startswith(".") for part in path.parts):
            pack.write(path, path.as_posix())
PY
  echo "$out/aime-signin-helper-$version-$browser.zip"
done
