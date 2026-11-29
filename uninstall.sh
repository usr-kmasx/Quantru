#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  --help) echo "Usage: ./uninstall.sh [--yes]"; exit 0;;
  --yes|"") [[ $# -le 1 ]] || exit 2;;
  *) echo "Usage: ./uninstall.sh [--yes]" >&2; exit 2;;
esac
if [[ "$(id -u)" == 0 ]]; then echo "Run as your normal user, not root." >&2; exit 1; fi

data="${XDG_DATA_HOME:-$HOME/.local/share}"
cache="${XDG_CACHE_HOME:-$HOME/.cache}"
app="$data/quantru/app"
app_id=io.github.quantru.App
if [[ "$data" != /* || "$cache" != /* ||
      -L "$data/quantru" || -L "$app" || -L "$cache/quantru" ||
      -e "$app/.git" || -L "$app/.git" ]]; then
  echo "Refusing to uninstall from an unsafe location: $app" >&2
  exit 1
fi
if [[ ! -e "$app" ]]; then
  echo "No Quantru installation found at $app."
  exit 0
fi
if [[ -L "$app/.installed" || -L "$app/.installing" ||
      ( ! -f "$app/.installed" && ! -f "$app/.installing" ) ]]; then
  echo "No Quantru installer marker found at $app." >&2
  exit 1
fi

if [[ "${1:-}" != --yes ]]; then
  printf 'Close Quantru and its server first.\nRemove %s, including local history, settings and models stored there? [y/N] ' "$app"
  read -r answer || exit 1
  [[ "$answer" == y || "$answer" == Y ]] || exit 1
fi

rm -f -- "$data/applications/$app_id.desktop" "$data/icons/hicolor/scalable/apps/$app_id.svg"
rm -rf -- "$data/quantru/webkit" "$cache/quantru/webkit" "$app"
rmdir -- "$data/quantru" "$cache/quantru" 2>/dev/null || true
echo "Quantru uninstalled."
