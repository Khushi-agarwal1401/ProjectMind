#!/bin/sh
set -eu

DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then DRY_RUN=1; shift; fi
if [ "$#" -ne 0 ]; then
  echo "Usage: scripts/install.sh [--dry-run]" >&2
  exit 2
fi

PYTHON=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    PYTHON="$(command -v "$candidate")"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "ProjectMind needs Python 3.11 or newer. Install Python 3.11+ and retry." >&2
  exit 2
fi

DATA_HOME=${XDG_DATA_HOME:-"$HOME/.local/share"}
APP_DIR="$DATA_HOME/projectmind"
VENV="$APP_DIR/venv"
COMMAND_LINK="$HOME/.local/bin/projectmind"
MARKER="$APP_DIR/install-method"

if command -v pipx >/dev/null 2>&1; then
  if pipx list --json 2>/dev/null | "$PYTHON" -c 'import json,sys; raise SystemExit(0 if "projectmind-cli" in json.load(sys.stdin).get("venvs", {}) else 1)' >/dev/null 2>&1; then
    ACTION="PIPX_DEFAULT_PYTHON='$PYTHON' pipx upgrade projectmind-cli"
  else
    ACTION="PIPX_DEFAULT_PYTHON='$PYTHON' pipx install projectmind-cli"
  fi
  printf 'Plan: use Python %s and pipx; run %s.\n' "$PYTHON" "$ACTION"
  [ "$DRY_RUN" -eq 0 ] || exit 0
  if pipx list --json 2>/dev/null | "$PYTHON" -c 'import json,sys; raise SystemExit(0 if "projectmind-cli" in json.load(sys.stdin).get("venvs", {}) else 1)' >/dev/null 2>&1; then
    PIPX_DEFAULT_PYTHON="$PYTHON" pipx upgrade projectmind-cli
  else
    PIPX_DEFAULT_PYTHON="$PYTHON" pipx install projectmind-cli
  fi
  mkdir -p "$APP_DIR"
  printf 'pipx\n' > "$MARKER"
  exit 0
fi

if command -v brew >/dev/null 2>&1; then
  printf 'Python %s is available, but pipx is missing. Install pipx with: brew install pipx\n' "$PYTHON"
  echo "Then rerun this installer. No ProjectMind files were changed."
  exit 2
fi

if [ -e "$APP_DIR" ] && { [ ! -d "$VENV" ] || [ ! -x "$VENV/bin/python" ]; }; then
  echo "Cannot use $APP_DIR: it exists but is not a ProjectMind virtual environment. Move it aside and retry." >&2
  exit 2
fi
if [ -e "$COMMAND_LINK" ] && [ ! -L "$COMMAND_LINK" ]; then
  echo "Cannot create $COMMAND_LINK: a non-symlink file already exists. Move it aside and retry." >&2
  exit 2
fi
if [ -L "$COMMAND_LINK" ] && [ "$(readlink "$COMMAND_LINK")" != "$VENV/bin/projectmind" ]; then
  echo "Cannot replace $COMMAND_LINK because it points elsewhere. Remove or rename that link first." >&2
  exit 2
fi

if [ -x "$VENV/bin/python" ]; then
  ACTION="upgrade the existing environment at $VENV"
else
  ACTION="create a virtual environment at $VENV"
fi
printf 'Plan: use Python %s; %s; install projectmind-cli from PyPI; link %s.\n' "$PYTHON" "$ACTION" "$COMMAND_LINK"
if [ "$DRY_RUN" -eq 1 ]; then
  echo "Dry run: no files were changed."
  exit 0
fi

mkdir -p "$APP_DIR"
if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --upgrade projectmind-cli
mkdir -p "$HOME/.local/bin"
if [ ! -L "$COMMAND_LINK" ]; then
  ln -s "$VENV/bin/projectmind" "$COMMAND_LINK"
fi
printf 'venv\n' > "$MARKER"
echo "Installed. Upgrade with: $VENV/bin/python -m pip install --upgrade projectmind-cli"
echo "Uninstall with: scripts/uninstall.sh"
case ":${PATH}:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "PATH advice: add $HOME/.local/bin to PATH in your shell configuration, then open a new shell." ;;
esac
