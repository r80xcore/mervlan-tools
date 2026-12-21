# MerVLAN local archives

Run on Linux with Python 3; Light also requires Git. Copy the complete `tools/`
directory between checkouts. No production runtime or device action is involved.

| Menu | CLI | Contents | Default output |
|---|---|---|---|
| 2: Light | `sh tools/tools.sh compress-for-audit --light` | Selected current source, tests, developer notes, experiment reports and manifests | `<root>/mervlan-audit.zip` |
| 3: Full diagnostic | `sh tools/tools.sh compress-for-audit --full` | Working files, generated experiment runs and raw evidence | `<root>/mervlan-audit-full.zip` |
| 4: Complete backup (private) | `sh tools/tools.sh backup` | All folder entries, including Git metadata, ignored/untracked files, attachments, backups, archives and private files | Beside the root: `<root-name>-backup-<UTC timestamp>-<unique suffix>.tar.gz` |

All modes include the exact `dev-tools/mervlan_ssh_credentials.md` connection
profile when present. The approved profile contains device addresses and paths
to external keys, not key contents or passwords. It remains ignored by Git.
Archive logs never print its contents. Including connection metadata does not
authorize SSH, deployment, or disruptive device operations.

## Selection and links

Light uses `light.gitignore`, an inverted allowlist evaluated by Git in an
isolated temporary repository. Tracked and untracked files follow the same
policy. Nested/global ignore files and the real index cannot alter selection.
Mandatory private/generated exclusions also have an independent writer guard.

Canonical runtime source, maintained tests/fixtures, tools and documentation
retain their existing source admissions. Experiment material has a narrower
positive allowlist: Markdown reports, `source-identities.json`, `source.sha256`,
`*-source.sha256`, `trust-generation.sha256`, and the named `SOURCE_SHA256.txt`,
`FINAL_SHA256.txt` and `R1_SOURCE_SHA256.txt` manifests. These are admitted in
experiment-area, revision and review folders: at most three directory levels
below `dev-tools/experiments/`. Every current experiment report folder fits
this boundary. Deeper context belongs in Full diagnostic.

Experimental Python/shell harnesses, arbitrary JSON, preservation/inventory
snapshots, artifact hash catalogs and copied runtime code belong in Full
diagnostic. Light prunes directories below the report-folder boundary before
opening them; selection does not depend on guessing every generated folder name.
The existing `runs/`, cloned `source/`, runtime `safety/` and QC-case exclusions
remain additional guards. New harnesses should put generated output under
`runs/` or `raw/`, with reports/manifests outside those trees.

Raw evidence, frozen trees, attachments, caches, backups and ZIPs stay excluded.
Only `dev-tools/evidence/README.md` is admitted from the main evidence directory.
Selected source symlinks still fail closed. Unknown production source classes
require policy review rather than silent omission.

Full diagnostic does not use the Light allowlist: it includes arbitrary working
file types/extensions, experiment runs, and raw evidence. It excludes `.git`,
attachments, backup directories, archives (`.zip`, `.tar`, `.tar.gz`, `.tgz`,
`.tar.bz2`, `.tar.xz`, `.7z`, `.rar`), caches, `node_modules`, temporary directories,
private configuration/key names and other conventional credential names.
`dev-tools/mervlan_ssh_credentials.md` is the exact exception in both audit modes;
other credential-named files, including example profiles, stay excluded.
Filename exclusions cannot identify secrets embedded in ordinary source files.

Full diagnostic stores symbolic links as Unix ZIP link entries. ZIP readers
vary in symlink extraction support. Complete backup uses tar symbolic links.
Neither follows relative, external, dangling or looping links. External SSH key
files are never pulled into an archive by a key path or symlink.

Complete backup applies no content exclusions. It preserves file bytes, Unix
permission bits, numeric UID/GID, modification times, empty directories and
symlink targets. Hardlinked files are stored as separate regular files. It is a
folder backup, not a disk image: ACLs, extended attributes, sparse allocation,
and external Git worktree metadata referenced by a `.git` file are not captured.
Special files such as sockets, FIFOs and device nodes fail explicitly rather
than being skipped or opened. Unsupported names (non-UTF-8, backslashes, unsafe
path components) also fail explicitly. The backup and its temporary file are
excluded if an explicit output is inside the root. Existing archives, including
old tool temporary files, are otherwise included. Store backups outside the
repository to avoid nesting previous backups. Keep complete backups private.

## CLI and publication

```sh
sh tools/tools.sh compress-for-audit --full --output /tmp/diagnostic.zip
sh tools/tools.sh backup --output /path/outside/tree/backup.tar.gz
python3 -B tools/compress_for_audit/verify_light.py --root "$PWD" mervlan-audit.zip
python3 -B tools/compress_for_audit/tests/audit_archive_test.py
```

The underlying `compress-for-audit.sh` accepts `--light` (default), `--full`,
`--backup`, `--root`/`-r`, `--output`/`-o`/`-OutputPath`, `--force`/`-Force`, and
`--no-force`. Modes are mutually exclusive. Relative output paths resolve below
the selected root. Missing output parents are created without following links.
The root and output path components must not be symlinks. Light requires the Git
worktree root; the other modes can back up a tree without Git metadata.

Audit outputs replace existing regular files by default; `--no-force` prevents
replacement. Backups always refuse existing output, even with `--force`.
Archives are created with private permissions (`600`). Each operation writes a
private temporary file beside the destination, reads back all payloads, checks
exact membership, sizes, SHA256 hashes and link targets, rechecks source
inventory, and publishes atomically. Failures preserve old output and remove
the operation's temporary archive. Created output parent directories may remain.
Success prints JSON with mode, output path, file/link/directory counts, compressed
bytes and `completeness: PASS`. Exit codes: 0 success, 1 packaging failure,
2 invalid CLI or missing Python.

ZIPs contain a `<root-basename>/` prefix and a generated audit manifest. Light
retains its format-1 size/hash manifest and policy SHA256. Full uses format 2
with entry types and symlink targets; its selection is defined in `audit_zip.py`,
not `light.gitignore`. Backups add no manifest or other synthetic source files.
The independent `verify_light.py` checks Light against Git selection and source
bytes without trusting the manifest as the expected inventory.

Keep the source tree quiescent during archiving. The tool detects ordinary
concurrent changes but does not create an atomic filesystem snapshot or defend
against a hostile process replacing directory ancestors. The historical
`compress-for-audit-backup.sh` is retained unchanged as reference and is not
called by any menu option.

Validation commands and the latest results are in [VALIDATION.md](VALIDATION.md).
