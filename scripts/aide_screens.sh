#!/usr/bin/env bash
# Aide "For you" screenshot runner.
#
#   scripts/aide_screens.sh <base_url> <out_dir> [route ...]
#
# For each route (default: "/") x theme (light, dark) x width (1280x900, 390x844)
# x workspace, takes a full-page screenshot at
#   <out_dir>/<name>-<route-slug>-<theme>-<width>.png
#
# Workspaces come from env AIDE_WS as space-separated "name=id" pairs
# (e.g. AIDE_WS="needed=ws_x not_pressing=ws_y"); unset = a single "current"
# screenshot with no workspace switching. Theme and workspace are applied via
# localStorage ('aide.theme', 'hr.workspaceId') then the page is reloaded.
set -euo pipefail

if [ $# -lt 2 ]; then
  echo "usage: $0 <base_url> <out_dir> [route ...]" >&2
  exit 2
fi
BASE="${1%/}"
shift
OUT_DIR="$1"
shift
ROUTES=("$@")
if [ "${#ROUTES[@]}" -eq 0 ]; then
  ROUTES=("/")
fi

SESSION="aide-screens"
CLI=(pnpx @playwright/cli "-s=$SESSION")
mkdir -p "$OUT_DIR"

if [ -n "${AIDE_WS:-}" ]; then
  WS_NAMES=()
  WS_IDS=()
  for pair in $AIDE_WS; do
    WS_NAMES+=("${pair%%=*}")
    WS_IDS+=("${pair#*=}")
  done
else
  WS_NAMES=("current")
  WS_IDS=("")
fi

pw() { "${CLI[@]}" "$@" >/dev/null; }

"${CLI[@]}" open --browser=chromium
trap 'pnpx @playwright/cli "-s=$SESSION" close >/dev/null 2>&1 || true' EXIT

for i in "${!WS_NAMES[@]}"; do
  name="${WS_NAMES[$i]}"
  ws_id="${WS_IDS[$i]}"
  for route in "${ROUTES[@]}"; do
    slug="${route#/}"
    slug="${slug%/}"
    slug="${slug//\//-}"
    slug="${slug:-home}"
    pw goto "$BASE$route"
    if [ -n "$ws_id" ]; then
      pw localstorage-set hr.workspaceId "$ws_id"
    fi
    for theme in light dark; do
      pw localstorage-set aide.theme "$theme"
      for wh in 1280x900 390x844; do
        w="${wh%x*}"
        h="${wh#*x}"
        pw reload
        sleep 1
        pw resize "$w" "$h"
        pw screenshot --filename "$OUT_DIR/$name-$slug-$theme-$wh.png" --full-page
      done
    done
  done
done
