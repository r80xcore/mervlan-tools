#!/bin/sh
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
VENV=${MERVLAN_TOOLS_VENV:-${XDG_DATA_HOME:-$HOME/.local/share}/mervlan-tools/venv}
if [ -n "${MERVLAN_TOOLS_PYTHON:-}" ]; then PY=$MERVLAN_TOOLS_PYTHON
elif [ -x "$VENV/bin/python" ]; then PY="$VENV/bin/python"
elif [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"
else PY=python3; fi
exec "$PY" -m mervlan_tools "$@"
