#!/bin/sh
set -eu

DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then DRY_RUN=1; shift; fi
if [ "$#" -ne 0 ]; then
  echo "Usage: scripts/uninstall.sh [--dry-run]" >&2
  exit 2
fi
DATA_HOME=${XDG_DATA_HOME:-"$HOME/.local/share"}
APP_DIR="$DATA_HOME/projectmind"
VENV="$APP_DIR/venv"
COMMAND_LINK="$HOME/.local/bin/projectmind"
METHOD=""
if [ -f "$APP_DIR/install-method" ]; then METHOD=$(cat "$APP_DIR/install-method"); fi

if [ "$METHOD" = "pipx" ] || { [ -z "$METHOD" ] && command -v pipx >/dev/null 2>&1 && pipx list --json 2>/dev/null | python3 -c 'import json,sys; raise SystemExit(0 if "projectmind-cli" in json.load(sys.stdin).get("venvs", {}) else 1)' >/dev/null 2>&1; }; then
  echo "Plan: run pipx uninstall projectmind-cli."
  [ "$DRY_RUN" -eq 0 ] || exit 0
  pipx uninstall projectmind-cli
  rm -f "$APP_DIR/install-method"
  rmdir "$APP_DIR" 2>/dev/null || true
  exit 0
fi

if [ -d "$VENV" ]; then
  if [ -L "$COMMAND_LINK" ] && [ "$(readlink "$COMMAND_LINK")" = "$VENV/bin/projectmind" ]; then
    echo "Plan: remove $COMMAND_LINK and the ProjectMind virtual environment at $VENV."
  elif [ -e "$COMMAND_LINK" ] || [ -L "$COMMAND_LINK" ]; then
    echo "Refusing to remove $COMMAND_LINK because it does not point to $VENV/bin/projectmind." >&2
    exit 2
  else
    echo "Plan: remove the ProjectMind virtual environment at $VENV."
  fi
  [ "$DRY_RUN" -eq 0 ] || exit 0
  if [ -L "$COMMAND_LINK" ]; then rm "$COMMAND_LINK"; fi
  rm -rf "$VENV"
  rm -f "$APP_DIR/install-method"
  rmdir "$APP_DIR" 2>/dev/null || true
  echo "ProjectMind virtual environment removed."
  exit 0
fi

echo "No ProjectMind pipx installation or installer-managed virtual environment was found." >&2
echo "For other installs use: python -m pip uninstall projectmind-cli" >&2
exit 2
