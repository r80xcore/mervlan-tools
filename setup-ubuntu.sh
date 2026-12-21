#!/bin/sh
# Explicit optional desktop dependency installation. No router contact.
set -eu
umask 077
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
VENV=${MERVLAN_TOOLS_VENV:-${XDG_DATA_HOME:-$HOME/.local/share}/mervlan-tools/venv}
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3,10))'; then
    printf '%s\n' 'Python 3.10+ is required.' >&2; exit 1
fi
case ${1:---gui} in
  --cli-only)
    printf '%s\n' 'CLI-only: no Qt or desktop packages will be installed.'
    exec env MERVLAN_TOOLS_PYTHON=python3 sh "$ROOT/tools.sh" doctor ;;
  --gui) ;;
  --help|-h) printf '%s\n' 'Usage: sh setup-ubuntu.sh [--gui|--cli-only]'; exit 0 ;;
  *) printf '%s\n' 'Unknown setup option. Use --help.' >&2; exit 2 ;;
esac
if [ -e "$VENV" ] && [ ! -f "$VENV/pyvenv.cfg" ]; then
    printf '%s\n' "Refusing to use existing non-venv directory: $VENV" >&2; exit 1
fi
if [ ! -x "$VENV/bin/python" ]; then
    printf '%s\n' "Creating optional desktop environment: $VENV"
    python3 -m venv "$VENV" || { printf '%s\n' 'Install python3-venv, then retry.' >&2; exit 1; }
fi
if ! "$VENV/bin/python" -c 'import importlib.util,sys; sys.exit(importlib.util.find_spec("PySide6") is None)'; then
    "$VENV/bin/python" -m pip install -r "$ROOT/requirements-gui.txt"
fi
# Check native Qt dependencies before launching; never run sudo automatically.
if ! MERVLAN_TOOLS_PYTHON="$VENV/bin/python" sh "$ROOT/tools.sh" gui-check --libraries-only; then
    printf '%s\n' 'Desktop setup needs the libraries reported above. Install the suggested packages, then rerun setup.' >&2
    exit 3
fi
printf '%s\n' 'Setup finished. Launch from a desktop session: sh tools.sh gui'
