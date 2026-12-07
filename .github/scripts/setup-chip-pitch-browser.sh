#!/usr/bin/env bash
# Set up the renderer before the publishing step injects its credentials.
set -euo pipefail
python_exec="$1"
if "$python_exec" -m playwright install --with-deps chromium; then
  chrome_path="$("$python_exec" - <<'PY'
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    print(p.chromium.executable_path)
PY
)"
else
  chrome_path="$(command -v google-chrome || command -v chromium || true)"
fi
[[ -n "$chrome_path" && -x "$chrome_path" ]]
echo "VORTEX_CHROMIUM_EXECUTABLE=$chrome_path" >> "$GITHUB_ENV"
echo "VX_REMOTION_BROWSER_EXECUTABLE=$chrome_path" >> "$GITHUB_ENV"
