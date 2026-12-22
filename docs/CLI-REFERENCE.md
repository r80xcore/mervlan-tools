# MerVLAN Tools v0.023 command reference

MerVLAN Tools provides an interactive native terminal menu (`./tools.sh menu`),
direct non-interactive CLI commands for scripting, a headless SSH session
server (`remote-session`), and a desktop GUI (`gui`).

## Invocation and global options

On **Ubuntu (native or companion)**:

```sh
./tools.sh [--version] [--repo PATH] [--profile PATH] <command> [args...]
./launch-gui.sh [--repo PATH] [--profile PATH] [--local | --remote]
```

On **Windows (remote-only companion)** from the extracted directory using the
prepared Python environment (or `.build-venv\Scripts\python.exe`):

```powershell
python -m mervlan_tools remote <subcommand> [args...]
python -m mervlan_tools gui --remote
python -m mervlan_tools gui-check [--libraries-only]
```

Global options (must appear **before** the subcommand):

| Option | Purpose |
| --- | --- |
| `--version` | Print toolkit version (`0.023`) and exit. |
| `--repo PATH` | Override the MerVLAN repository checkout for this native invocation only. Refused for `remote` and `gui --remote`. |
| `--profile PATH` | Override the connection profile file for this native invocation only. Refused for `remote` and `gui --remote`. |

Use `<command> --help` on any command or subcommand for the exact parser
contract. Direct commands never prompt for input.

## Output and exit codes

Successful machine-readable commands print one JSON object to stdout with
`"schema": 1` and operation-specific fields. `--version`, `--help`, and
`--plain` enrollment/revocation commands print plain text. Errors and remote
progress go to stderr.

Treat all output from a private workspace as private. Exit `0` can accompany a
row with `unknown` or a preview with `unchanged` — always inspect operation
fields (`status`, `state`, `completeness`).

| Exit | Meaning |
| --- | --- |
| 0 | Terminal result returned. Check operation fields (`status`, `state`, `completeness`). |
| 1 | Operation failed, SSH client error, or a terminal scratch/live receipt reported failure. |
| 2 | Invalid CLI syntax. Also returned for partial evidence/deletion or an unauthenticated router probe. |
| 3 | Refusal: missing acknowledgement/approval, stale identity, unavailable capability, or incompatible host. |
| 4 | Mutation outcome unknown. Reconnect and inspect the relevant inventory/receipt or host state before acting again. Never auto-retry. |
| 130 | Native command interrupted by the operator (Ctrl+C). |

---

## Top-level and utility commands

| Command | Platform | Description |
| --- | --- | --- |
| `menu` | Ubuntu | Launch the interactive 15-option native terminal menu (default when `./tools.sh` is run with no arguments). |
| `gui [--local \| --remote]` | Ubuntu / Windows | Launch the desktop workspace chooser, or jump directly into `--local` (Ubuntu only) or `--remote`. |
| `doctor` | Ubuntu | Print local dependency/environment diagnostics (JSON). |
| `gui-check [--libraries-only]` | Ubuntu / Windows | Check Qt desktop prerequisites without starting Qt. |
| `status` | Ubuntu | Print active configuration, repository, branch, HEAD, and profile overview. |
| `repo info` | Ubuntu | Print selected repository metadata. |
| `desktop-entry {shortcut,autostart} --ack-desktop` | Ubuntu | Create an opt-in user application menu entry (`shortcut`) or login entry (`autostart`) pointing at the current extracted directory. |
| `remote-session [FLAGS]` | Ubuntu | Start the stdin/stdout JSON-lines headless session used over SSH. Read-only by default; no network listener. |

### `remote-session` capability flags

`remote-session` is normally started on demand by the companion over OpenSSH
based on the saved connection profile's permissions:

- `--allow-archive-create` — reviewed non-overwriting Light/Full audit creation
- `--allow-config-write` — reviewed Ubuntu config saves, profile creation/edits, and managed router key creation/retirement
- `--allow-router-collect` — reviewed private router evidence collection on Ubuntu
- `--allow-tests` — trusted checkout and router tests
- `--allow-test-restarts` — guarded test interruptions with test and collection permission
- `--allow-device-restarts` — confirmed standalone wireless restarts and reboots
- `--allow-deployment-write` — reviewed private deployment backups and router scratch staging
- `--allow-live-replacement` — reviewed live file replacement and restore on one pinned router
- `--allow-router-actions` — confirmed MAIN router actions, live MAIN settings saves, and source logs
- `--allow-artifact-download` — scoped private artifact transfer to the companion

### Standalone helper modules and shell scripts

- `sh setup-ubuntu.sh [--gui | --cli-only | --help]` — inspect Ubuntu environment (`--cli-only`) or create/populate a desktop Qt venv (`--gui`).
- `python3 -m mervlan_tools.parity_check PROFILE` — compare local Ubuntu workspace/inventory against a verified loopback SSH profile (`127.0.0.1` / `::1`).
- `windows_launcher.py [--portable-ssh]` — Windows graphical launcher entrypoint (`--portable-ssh` is used by `Get-Portable-OpenSSH.cmd` to open the portable OpenSSH setup prompt).

---

## Interactive native menu (`./tools.sh menu`)

Requires an interactive terminal (Ctrl+D or `q` exits cleanly with code `0`).
Every confirmation applies only to the exact operation just displayed.

1. **Overview** — show active repo, branch, HEAD, profile, and paths (`status`).
2. **Configure paths** — interactively update `repo`, `profile_source`, `profile`, `key`, `data`, `archive_location`, `archive_dir` (blank keeps current; `-` clears an optional path).
3. **Light audit ZIP** — create a Light audit (prompts for privacy policy and output path).
4. **Full diagnostic ZIP** — create a Full diagnostic audit.
5. **Complete folder backup (private)** — create an unfiltered private folder backup.
6. **Verify Light archive** — independently verify a Light ZIP against the selected checkout and original privacy policy.
7. **Launch desktop GUI** — start the Qt desktop application.
8. **View/edit connection profile** — inspect the active profile and optionally apply validated field edits.
9. **Create local SSH key** — generate a local unencrypted ED25519 key pair without overwriting.
10. **List or delete selected audits** — list discovered audit ZIPs and permanently delete explicitly selected deletable entries.
11. **ASUS router identity guide** — inspect key correspondence and print manual ASUS enrollment/removal guidance.
12. **Router trust and diagnostics** — sub-menu for `discover`, `pin`, `probe`, `collect`, `list`, and `plan` (reboot qualification dry-run).
13. **Create private profile template** — write a new blank data-only connection profile template (never overwrites).
14. **Review documentation branch** — preview documentation branch reference diffs and optionally write a private fixture ZIP.
15. **Compare or stage mapped files** — deployment sub-menu for `compare`, `diff`, `plan`, `backup`, `stage`, and `list`.

---

## Native Ubuntu commands

### Configuration, profile, and local router keys

```sh
./tools.sh config show
./tools.sh config validate
./tools.sh config template [--output PATH]
./tools.sh config set [--repo PATH] [--profile PATH] [--key PATH] \
                      [--data PATH] [--archive-dir PATH] \
                      [--archive-location {private,custom,repository}] \
                      [--profile-source {auto,repository,custom}]
```

Passing an empty string (`""`) to a path flag in `config set` clears that path.

```sh
./tools.sh profile show
./tools.sh profile edit --expect-sha256 HASH --field NAME=VALUE [--field ...]

./tools.sh key create DESTINATION --ack-unencrypted
./tools.sh key public KEY_PATH
./tools.sh key guide [--key-path PATH]
./tools.sh key managed-list
./tools.sh key managed-create --ack-unencrypted
```

### Archives and audit inventory

```sh
./tools.sh archive light  [--privacy {shareable,private}] (--ack-review | --ack-private) [-o FILE] [--force]
./tools.sh archive full   [--privacy {shareable,private}] (--ack-review | --ack-private) [-o FILE] [--force]
./tools.sh archive backup --ack-private [-o FILE]
./tools.sh archive verify-light FILE [--privacy {private,shareable}]
./tools.sh archive list [--directory DIR]
./tools.sh archive delete --select PATH IDENTITY [--select PATH IDENTITY ...] --confirm-delete
```

- `archive light` and `archive full` default to `--privacy shareable` unless `--ack-private` is passed; `archive backup` is always private and never overwrites (`--force` is refused on backups).
- `archive verify-light` defaults to `--privacy private`; pass `--privacy shareable` when verifying a shareable Light archive.
- `archive list --directory DIR` includes an additional browse-only directory (items there are marked non-deletable).
- Legacy archive aliases `compress`, `compress-for-audit`, `compress_for_audit`, and `backup` remain accepted as the first argument (`--light`, `--full`, `--backup`, `--no-force`, `-r`/`--root PATH`) with the same acknowledgement rules.

### Router trust, diagnostics, and key retirement

```sh
./tools.sh router targets
./tools.sh router discover ROLE
./tools.sh router pin ROLE --host HOST --port PORT --verified-fingerprint SHA256:...
./tools.sh router pin-known-host ROLE --host HOST --port PORT --reviewed-fingerprint SHA256:...
./tools.sh router probe ROLE
./tools.sh router collect --target ROLE [--target ...] [--mode {baseline,evidence}] [--name NAME] --ack-private
./tools.sh router evidence
./tools.sh router retire-review KEY_PATH
./tools.sh router retire --review-json JSON --confirm-retire
./tools.sh router reboot-plan CASE
```

- `router collect` accepts `--target all` or repeated explicit roles (`MAIN`, `NODE1`, ...). `--mode evidence` requires a safe 1–64 character `--name`.
- `router reboot-plan CASE` runs a read-only dry-run plan for `matrix`, `both`, `MAIN`, `NODE1`, or `RUN01`–`RUN11`.
- See [ROUTER-DIAGNOSTICS.md](ROUTER-DIAGNOSTICS.md) for onboarding and trust rules.

### Deployment, staging, live replacement, and rehearsal

```sh
./tools.sh deployment compare --role ROLE
./tools.sh deployment diff    --role ROLE KEY
./tools.sh deployment plan    --role ROLE --mode {preview,selected,full} [KEYS...]
./tools.sh deployment backup  --role ROLE --plan PLAN.json --reviewed PLAN_ID
./tools.sh deployment stage   --role ROLE --plan PLAN.json --reviewed PLAN_ID --backup RECEIPT_ID
./tools.sh deployment list

./tools.sh deployment apply     --plan PLAN.json --reviewed PLAN_ID
./tools.sh deployment restore   --backup BACKUP_ID [--file KEY ...] [--reviewed RESTORE_ID]
./tools.sh deployment originals BACKUP_ID
./tools.sh deployment rehearse  KEY [KEYS...] [--include-nodes] [--restore-originals] [--reviewed REHEARSAL_ID]
```

- `deployment restore` without `--reviewed` performs a read-only restore review; pass the returned review ID with `--reviewed` (and the exact same `--file KEY` subset) to execute live restore.
- `deployment rehearse` operates on disposable fixtures only (omitting `--reviewed` performs a read-only review).
- See [DEPLOYMENT.md](DEPLOYMENT.md) and [DAILY-ACCEPTANCE.md](DAILY-ACCEPTANCE.md) for admission rules and recovery steps.

### Documentation branch references

```sh
./tools.sh docs preview --branch BRANCH > docs-review.json
./tools.sh docs apply-fixture --branch BRANCH --reviewed REVIEW_ID
```

Preview inspects the tracked `README.md` and `docs/HELP.md` in the selected
checkout and returns `id`, `status` (`preview` or `unchanged`), `checkout`,
`source_branch`, `branch`, `files`, and a zero-context unified `diff`.
`apply-fixture` revalidates the review and writes both candidate documents to
`documentation-fixtures/<id>.zip` under private data without modifying Git or
checkout files.

---

## Remote companion commands (`remote ...`)

Available on both **Ubuntu** (`./tools.sh remote ...`) and **Windows**
(`python -m mervlan_tools remote ...`). All remote profiles, client keys, and
Ubuntu host pins are stored client-locally, separate from router identities.

### Client profiles, keys, and host trust

```sh
./tools.sh remote profile list
./tools.sh remote profile show CONNECTION
./tools.sh remote profile set CONNECTION --host HOST --user USER --tools-path UBUNTU_DIR \
    [--port 22] [--key KEY_PATH] [--connect-timeout 10] [--request-timeout 300] \
    [--edit] \
    [--allow-archive-create] [--allow-config-write] [--allow-router-collect] \
    [--allow-deployment-write] [--allow-live-replacement] [--allow-router-actions] \
    [--allow-artifact-download]

./tools.sh remote key suggest        CONNECTION
./tools.sh remote key create         CONNECTION [--key PATH] --ack-unencrypted
./tools.sh remote key public         CONNECTION [--key PATH]
./tools.sh remote key enroll-command CONNECTION [--key PATH] [--plain]
./tools.sh remote key revoke-command CONNECTION [--key PATH] [--plain]
./tools.sh remote key retire-review  CONNECTION [--key PATH]
./tools.sh remote key retire         CONNECTION [--key PATH] --review-json JSON --confirm-retire

./tools.sh remote trust-scan  CONNECTION
./tools.sh remote trust       CONNECTION --fingerprint SHA256:...
./tools.sh remote trust-clear CONNECTION --expect-fingerprint SHA256:...
```

See [CLIENT-SETUP.md](CLIENT-SETUP.md) for independent host fingerprint
verification before calling `remote trust`.

### Remote workspace, audits, docs, and downloads

```sh
./tools.sh remote test             CONNECTION
./tools.sh remote status           CONNECTION
./tools.sh remote config           CONNECTION
./tools.sh remote list             CONNECTION
./tools.sh remote router-key-guide CONNECTION

./tools.sh remote verify-light CONNECTION --path PATH --identity IDENTITY --privacy {shareable,private}
./tools.sh remote create       CONNECTION --mode {light,full} --repo REPO --head HEAD (--ack-review | --ack-private)

./tools.sh remote docs preview CONNECTION --branch BRANCH

./tools.sh remote download CONNECTION {audit,evidence,backup} SELECTION DESTINATION \
    [--identity IDENTITY] [--expect-sha256 DIGEST] --ack-private
```

- `remote download` without `--expect-sha256` performs a read-only artifact review and returns the SHA-256 digest; pass `--expect-sha256 DIGEST` to download without overwriting `DESTINATION`.

### Remote router operations

Note that `remote router` places `CONNECTION` **before** the router action:

```sh
./tools.sh remote router CONNECTION targets
./tools.sh remote router CONNECTION discover ROLE
./tools.sh remote router CONNECTION pin ROLE --host HOST --port PORT --verified-fingerprint SHA256:...
./tools.sh remote router CONNECTION pin-known-host ROLE --host HOST --port PORT --reviewed-fingerprint SHA256:...
./tools.sh remote router CONNECTION probe ROLE
./tools.sh remote router CONNECTION collect --target ROLE [--target ...] [--mode {baseline,evidence}] [--name NAME] --ack-private
./tools.sh remote router CONNECTION evidence
./tools.sh remote router CONNECTION retire-review KEY_PATH
./tools.sh remote router CONNECTION retire --review-json JSON --confirm-retire

# Host configuration & onboarding (require --allow-config-write):
./tools.sh remote router CONNECTION identity-list
./tools.sh remote router CONNECTION identity-create --ack-unencrypted
./tools.sh remote router CONNECTION host-config-save --configuration-json JSON --ack-write
./tools.sh remote router CONNECTION profile-location
./tools.sh remote router CONNECTION profile-inspect
./tools.sh remote router CONNECTION profile-create --destination PATH --ack-write
./tools.sh remote router CONNECTION profile-edit --destination PATH --ack-write \
    --expect-sha256 HASH --expect-identity ID --field NAME=VALUE [--field ...]
```

### Remote deployment operations

Note that `remote deployment` places `CONNECTION` **after** the deployment action:

```sh
./tools.sh remote deployment compare CONNECTION --role ROLE
./tools.sh remote deployment diff    CONNECTION --role ROLE KEY
./tools.sh remote deployment plan    CONNECTION --role ROLE --mode {preview,selected,full} [KEYS...]
./tools.sh remote deployment backup  CONNECTION --role ROLE --plan PLAN.json --reviewed PLAN_ID
./tools.sh remote deployment stage   CONNECTION --role ROLE --plan PLAN.json --reviewed PLAN_ID --backup RECEIPT_ID
./tools.sh remote deployment list    CONNECTION
```

---

## GUI-only features in v0.023

The following v0.023 operations are supported in the desktop GUI (native Ubuntu
and companion with the matching connection permissions) and over
`remote-session`, but do not currently have direct CLI subcommands:

- **Router Actions** (confirmed MAIN actions, live action status polling, and device/worker source log viewer) — gated by `--allow-router-actions` for companions.
- **MAIN Settings editor & migration preview** — gated by `--allow-router-actions` for companion saves.
- **Companion live replacement & restore** — gated by `--allow-live-replacement` in the GUI; direct CLI `deployment apply` / `deployment restore` remain native Ubuntu commands.

### Device recovery

The remote profile and session option `--allow-device-restarts` enables
confirmed standalone recovery actions in the desktop. Test interruptions
require `--allow-tests --allow-router-collect --allow-test-restarts`.
See [Tests and recovery](ROUTER-TEST-PLAN.md) for private history and export.
