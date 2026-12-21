#!/bin/sh
# Self-contained Linux audit and backup tool. Keep audit_zip.py and light.gitignore here.
set -u
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P) || exit 2
if ! command -v python3 >/dev/null 2>&1; then
    printf '[ERROR] python3 is required for archive packaging.\n' >&2
    exit 2
fi
exec python3 "$SCRIPT_DIR/audit_zip.py" "$@"
