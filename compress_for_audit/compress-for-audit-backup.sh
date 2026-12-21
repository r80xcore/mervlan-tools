#!/usr/bin/env bash

# Portable MerVLAN audit archive creator for Ubuntu/Linux.
# In the standard layout this script lives at tools/compress_for_audit/ and
# defaults to archiving the MerVLAN repository root two directories above it.
# --root can override that location when the tool is copied elsewhere.

set -uo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
TOOLS_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd -P)
PROJECT_ROOT=$(cd -- "$TOOLS_ROOT/.." && pwd -P)
ROOT="${MERVLAN_PROJECT_ROOT:-$PROJECT_ROOT}"
OUTPUT_PATH=""
FORCE=1

usage() {
    cat <<'USAGE'
MerVLAN audit archive creator for Ubuntu/Linux

Usage:
  compress-for-audit.sh [--root DIR] [--force|--no-force] [--output PATH]

Defaults:
  --root     MerVLAN root (two directories above this script)
  --output   <root>/mervlan-audit.zip
  --force    Replace an existing archive

Relative output paths are resolved below the selected audit root.
USAGE
}

while (($# > 0)); do
    case $1 in
        --root|-r)
            if (($# < 2)); then
                printf '[ERROR] %s requires a directory.\n' "$1" >&2
                exit 2
            fi
            ROOT=$2
            shift 2
            ;;
        --force|-Force)
            FORCE=1
            shift
            ;;
        --no-force)
            FORCE=0
            shift
            ;;
        --output|-o|-OutputPath)
            if (($# < 2)); then
                printf '[ERROR] %s requires a path.\n' "$1" >&2
                exit 2
            fi
            OUTPUT_PATH=$2
            shift 2
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            printf '[ERROR] Unknown argument: %s\n\n' "$1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [[ ! -d $ROOT ]]; then
    printf '[ERROR] Audit root is not a directory: %s\n' "$ROOT" >&2
    exit 2
fi
ROOT=$(cd -- "$ROOT" && pwd -P)

if [[ -z $OUTPUT_PATH ]]; then
    FULL_OUTPUT_PATH="$ROOT/mervlan-audit.zip"
elif [[ $OUTPUT_PATH == /* ]]; then
    FULL_OUTPUT_PATH=$OUTPUT_PATH
else
    FULL_OUTPUT_PATH="$ROOT/$OUTPUT_PATH"
fi

if ! command -v python3 >/dev/null 2>&1; then
    printf '[ERROR] python3 was not found. Install it with: sudo apt install python3\n' >&2
    exit 2
fi

python3 - "$ROOT" "$FULL_OUTPUT_PATH" "$FORCE" <<'PY'
import json
import os
import sys
import uuid
import zipfile

root = os.path.realpath(sys.argv[1])
output = os.path.abspath(sys.argv[2])
force = sys.argv[3] == "1"

if not output.endswith(".zip"):
    raise SystemExit("Output path must end in .zip.")
if output == root:
    raise SystemExit("Output path cannot be the addon directory.")
if os.path.isdir(output):
    raise SystemExit(f"Output path is a directory: {output}")
if os.path.isfile(output) and not force:
    raise SystemExit(f"Archive already exists: {output}. Re-run with --force to replace it.")

output_directory = os.path.dirname(output)
os.makedirs(output_directory, exist_ok=True)
temporary = os.path.join(
    output_directory, ".mervlan-audit-" + uuid.uuid4().hex + ".zip"
)
excluded_files = {os.path.abspath(output), os.path.abspath(temporary)}
excluded_folders_folded = {".codex-remote-attachments"}
file_count = 0
skipped_backup_folders = 0
skipped_git_folders = 0
skipped_excluded_folders = 0


def add_directory(directory: str, archive_prefix: str, archive: zipfile.ZipFile) -> None:
    global file_count, skipped_backup_folders
    global skipped_git_folders, skipped_excluded_folders

    entries = sorted(os.scandir(directory), key=lambda item: item.name.casefold())
    for item in entries:
        if item.is_symlink():
            raise RuntimeError(f"Refusing to follow symlink in addon: {item.path}")

        entry_name = archive_prefix + item.name
        if item.is_dir(follow_symlinks=False):
            name_folded = item.name.casefold()
            if name_folded in excluded_folders_folded:
                skipped_excluded_folders += 1
                continue
            if name_folded == ".git":
                skipped_git_folders += 1
                continue
            if name_folded in {"backup", "backups"}:
                skipped_backup_folders += 1
                continue

            archive.writestr(entry_name + "/", b"")
            add_directory(item.path, entry_name + "/", archive)
            continue

        if not item.is_file(follow_symlinks=False):
            raise RuntimeError(f"Refusing to archive non-regular file: {item.path}")
        if os.path.abspath(item.path) in excluded_files:
            continue

        archive.write(item.path, entry_name, compress_type=zipfile.ZIP_DEFLATED)
        file_count += 1


try:
    with zipfile.ZipFile(
        temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as archive:
        root_name = os.path.basename(root.rstrip(os.sep))
        archive.writestr(root_name + "/", b"")
        add_directory(root, root_name + "/", archive)

    os.replace(temporary, output)
except Exception:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
    raise

print(json.dumps({
    "archive": output,
    "files": file_count,
    "skipped_backup_folders": skipped_backup_folders,
    "skipped_git_folders": skipped_git_folders,
    "skipped_excluded_folders": skipped_excluded_folders,
}, separators=(",", ":")))
PY
rc=$?
if ((rc != 0)); then
    printf '[ERROR] Audit archive creation failed.\n' >&2
    exit "$rc"
fi
