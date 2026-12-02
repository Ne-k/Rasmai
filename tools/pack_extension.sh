#!/usr/bin/env bash
# Zip extension/ for the Chrome Web Store and addons.mozilla.org.
# The one manifest serves both browsers, so the two zips hold the same files.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
ext="$root/extension"
out="$root/dist"
version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$ext/manifest.json")"

mkdir -p "$out"
for browser in chrome firefox; do
  zip_path="$out/aime-signin-helper-$version-$browser.zip"
  rm -f "$zip_path"
  # manifest.json must sit at the zip root, and tests/screenshots stay out
  (cd "$ext" && zip -qr -X "$zip_path" . -x 'test/*' '.*' '*/.*')
  echo "$zip_path"
done
