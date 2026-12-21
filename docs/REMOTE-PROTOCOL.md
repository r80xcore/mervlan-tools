# Remote session protocol 1 — v0.003-D

## Architecture and current limits

Three first-class modes: Ubuntu native (local GUI/CLI), Ubuntu remote (client on Ubuntu), Windows remote (client on Windows). The latter two will use **one** remote backend, one connection manager, one GUI, and one protocol. All repository, profile, archive and future router operations run on the Ubuntu operational host. Client window preferences, host SSH identity and host trust records belong to the client. The host's router keys never travel to a client. D implements the headless server-side protocol only, not a remote GUI or integrated SSH client. No listener, extra port, HTTP service, daemon or Qt dependency. Windows server operation is not supported or tested.

## Launch and transport

`sh tools.sh remote-session` starts a single session over redirected stdin and stdout (stdout may be displayed in a terminal for the local smoke test). The CLI launcher resolves its installation independently of working directory. Existing `--repo` / `--profile` invocation overrides may be supplied by the **host launch command**, before `remote-session`; no client request can change these. Default session capabilities are read-only. `remote-session --allow-archive-create` adds a narrowly scoped audit creation capability; it is an explicit invocation option, not persisted policy or authorization against a hostile SSH account. No other mutations are remotely available. No TTY; do not merge stderr into stdout.

The intended SSH transport is the existing SSH server, under the maintainer's trusted Ubuntu user account. Use an already verified host key, explicit client identity, strict checking, no password fallback, and no agent forwarding. The future client must validate the host fingerprint at enrollment, refuse changed keys, separate host connection keys from router credentials, use `-T`, and invoke only the selected toolkit entry point. D does not configure SSH, start sshd, enroll keys, or provide an SSH client. An authenticated shell account already has its OS permissions; this operation allowlist does not sandbox or restrict that account's other SSH commands. Do not expose it as a multi-tenant service or allow untrusted users access to the account. Configuration, addresses, paths, source and audit metadata are private.

## Wire format

UTF-8 newline-delimited JSON objects. One outstanding request at a time; send and wait for its terminal response before the next request. No batching, pipelining, notifications, arbitrary method invocation or remote shell commands. Max request 65,536 bytes including newline; max response 8,388,608 bytes including newline. IDs are strictly increasing positive integers within a session (max 2^31-1), not durable idempotency keys. Duplicate members, invalid UTF-8/JSON, incomplete/oversized frames or repeated IDs terminate the session. A result frame or error frame terminates the current request; progress frames do not. Stdout is protocol only; existing engine logs go to stderr (drain both streams in a future client). No protocol banners before the handshake.

First request must negotiate protocol 1:

```json
{"id":1,"op":"hello","params":{"protocol":1}}
```

Response:

```json
{"id":1,"type":"result","result":{"protocol":1,"version":"0.003-D","operations":["config.get","workspace.get","archive.list","archive.verify-light"],"router_operations":false,"archive_create":false,"sequential":true,"max_request_bytes":65536,"max_response_bytes":8388608}}
```

Do not infer capabilities from package version. Unavailable operations refuse. Handshake is mandatory; an incompatible protocol terminates. Server configuration is loaded at handshake and compared to current saved configuration before each operation; changes refuse until reconnect. Environment overrides remain host-owned. This is a cooperative snapshot, not an atomic lock on repo/config files, and does not freeze the checkout or profile. Do not use D for concurrent mutations or deployment.

| Operation | Exact params | Result |
|---|---|---|
| `config.get` | `{}` | Validated saved configuration, config/data path suggestions. |
| `workspace.get` | `{}` | Existing backend workspace shape, including repository/branch/HEAD, effective profile metadata and destination hint. |
| `archive.list` | `{}` | Existing backend audit inventory from configured locations only. Remote deletion always false. |
| `archive.verify-light` | `path`, `identity`, `privacy` | Current listed Light archive; exact reviewed stat identity, explicit private/shareable policy. Recognized policy must match, older unknown policy may be explicitly selected. Recheck inventory before and after independent verification. |
| `archive.create` | `mode`, `privacy`, `acknowledged`, `repo`, `head` | Available only in opted-in session; Light or Full ZIP, explicit privacy review (`true`), matching reviewed repo and HEAD. Server chooses output; no client-supplied output, force or backup. |
| `session.close` | `{}` | `{"closed":true}`, normal session termination. |

Every request has exactly `id`, `op`, `params`. No extra params, client config objects, arbitrary files/directories or command strings. The caller must display privacy warnings before requesting creation. Credential-excluding is not a public-sharing guarantee; private and Full may include sensitive evidence. Creation uses the existing core with `force=False`, including its publication and privacy checks. Canonical existing destination refuses rather than overwrites. Repository/HEAD matching is a preflight only; the engine's existing source inventory checks remain authoritative, not a snapshot of dirty source at approval time.

Examples (use real values returned by the host, never infer paths on the client):

```json
{"id":2,"op":"workspace.get","params":{}}
{"id":3,"op":"archive.list","params":{}}
{"id":4,"op":"session.close","params":{}}
```

Response envelopes:

```json
{"id":2,"type":"result","result":{}}
{"id":2,"type":"progress","message":"Inventory: light"}
{"id":2,"type":"error","code":"refused","message":"Operation unavailable in this session."}
```

The result example is illustrative (actual result varies by operation). Progress is real writer phase information plus operation start/selected destination; no fabricated percentages. A malformed request gets `id:null, type:error, code:protocol_error` where possible. Other error codes: `incompatible` (handshake), `refused` (explicit validation/refusal), `failed` (read operation failed), `outcome_unknown` (creation exception or response too large). Errors do not imply rollback. Session process exit 0 means normal EOF/close, not success of every request; exit 3 means negotiation/protocol refusal; exit 1 means transport/response failure. Clients must inspect each terminal frame.

## Connection loss and concurrency

The server executes sequentially per session, not across all processes. A detected broken progress pipe aborts the current archive call, with the original engine's cleanup path. SSH disconnect/SIGHUP or process kill can occur anywhere and may interrupt cleanup. A result can be lost **after successful publication**. If the connection ends without a terminal result, classify the operation as unknown, reconnect in read-only mode and inspect the destination/inventory. Do not automatically replay, delete or retry. A successful EOF does not confirm a missing result. Do not assume a detached job continues, a request can be cancelled, or a reconnect resumes progress. There is no durable job ledger or cross-process admission lock in D. No remote deletion, config/profile writes, key operations, downloads, arbitrary file browsing, complete backup, overwrite, router access, deployment or restoration. These require separate reviewed contracts; do not add them merely by exporting LocalBackend methods. Future SSH client needs bounded reads, connection/request timeouts, worker-thread I/O, and explicit unknown state on disconnect.

## Native acceptance (no network required)

Extract D separately. Use the existing configuration. This read-only smoke test does not create an audit or contact routers:

```sh
cd /path/to/mervlan-tools-v0.003-D
sh tools.sh --version
printf '%s\n' \
  '{"id":1,"op":"hello","params":{"protocol":1}}' \
  '{"id":2,"op":"workspace.get","params":{}}' \
  '{"id":3,"op":"archive.list","params":{}}' \
  '{"id":4,"op":"session.close","params":{}}' | \
  env -u DISPLAY -u WAYLAND_DISPLAY MERVLAN_TOOLS_PYTHON=/usr/bin/python3 sh tools.sh remote-session
echo "Exit: $?"
```

Expected: four JSON result frames, protocol 1 and D version, correct repo/audit inventory, `archive_create:false`, `closed:true`, exit 0. Output contains private configuration metadata; redact before sharing if appropriate. Run fixture tests (no actual config edits, network or router contact):

```sh
/usr/bin/python3 -m unittest discover -s tests -p test_remote_session.py -v
```

Expected 13 tests OK. Then run the unchanged native Qt smoke suite as in BC-R1 if desired. Actual SSH transport, Ubuntu remote GUI and Windows remote GUI are not qualified by these tests. The next milestone is the shared SSH connection manager/remote backend, first tested with an Ubuntu remote client, then Windows. No need to install or change an SSH server just to run D.

## v0.005-A1 optional read-only capability

Protocol 1 base required operations remain unchanged. `router.identity-guide` is an optional additional operation advertised by A1 servers. Its params must be exactly `{}`. It resolves the configured router identity on Ubuntu and returns canonical public data, SHA256 fingerprint, selected key/public paths, correspondence status, public sidecar presence, configured device names and manual enrollment/removal guidance. No arbitrary path input, private bytes, router network access, enrollment or mutation. `router_operations` remains false. An old server remains compatible and lacks this capability. An old client filters it out. The same-host parity helper accepts this optional read-only capability while refusing other unexpected exposed operations in its scope. Remote generation/deletion are not enabled.

## v0.005-A2 — explicit host configuration session

A2 adds the independent invocation flag `--allow-config-write`. Default
sessions remain read-only apart from the existing independently opted-in ZIP
creation capability. The connection editor has a separate unchecked-by-default
permission checkbox; the client adds the flag only if saved/checked. This is
a workflow guard for a trusted SSH account, not a sandbox or server ACL.

| Optional operation | Exact params | Result |
|---|---|---|
| `config.save` | `configuration` (all seven existing config fields), `acknowledged: true` | Atomically saved, normalized host settings and config paths; updates the current session snapshot. Paths must be absolute Ubuntu paths or empty. Newly selected key overrides are inspected on Ubuntu before saving. |
| `router.identity-create` | `acknowledged: true` | Creates a unique unencrypted ED25519 pair under the host configuration directory's private `router-identities` subdirectory. Returns only public guide data. Does not select it or overwrite a prior pair. |
| `router.identity-list` | `{}` | At most 500 owned private regular generated key paths in the fixed directory. No arbitrary path listing, public or private file bytes. |

All three are negotiated together, separately from archive creation. The client
rejects unsolicited or partial capability sets. The base protocol and
`router.identity-guide` remain unchanged; `router_operations` remains false.
If the new permission is enabled against an older server, connection may fail
because that server does not understand the launch flag; turn it off for old
hosts. Old saved profiles (without the new field) are read-only for configuration.

No filesystem browsing, remote credentials-profile file edit/template, key
deletion, arbitrary command dispatch, router connection, or deployment is added.
No private key bytes cross the wire. The existing cooperative snapshot check
applies before every operation; no cross-process lock. An unexpected server
exception, malformed/lost terminal mutation result or disconnect means unknown.
Do not replay automatically; reconnect and review configuration or the managed
key list first. Creation and selection are deliberately separate. Audit exclusion
protects the managed directory even when no generated key is selected; private
complete backups retain their original entire-folder warning.

## v0.006 — router trust, diagnostics and scoped onboarding

The companion still opens the single authenticated Ubuntu session. Ubuntu
resolves the effective router profile and performs all router networking.
Protocol 1's `router_operations: false` remains the legacy workflow-write
indicator. Negotiate each named operation independently. The following
read-only router operations and private host inventory are available by name
on v0.006 hosts.

| Operation | Exact params | Result |
|---|---|---|
| `router.targets` | `{}` | Configured roles, endpoints and saved public fingerprints. |
| `router.discover` | `role` | Unverified host-key candidates and saved-pin comparison. |
| `router.probe` | `role` | Strict authentication state and observed read-only capabilities. |
| `evidence.list` | `{}` | At most 200 private capture summaries and host paths. |

Reviewed evidence creation requires the independent launch flag
`--allow-router-collect` and the matching saved client preference. It
adds `router.collect` with `roles` (configured role list or `["all"]`),
`mode`, `name`, and `acknowledged: true`. The host chooses the unique
private output. The terminal result distinguishes complete, partial and
failed captures. No terminal response means the evidence outcome is unknown.

The existing `--allow-config-write` opt-in adds these onboarding operations.

| Operation | Exact params | Result |
|---|---|---|
| `router.pin` | `role`, reviewed `endpoint` (role, host, port), independently verified `fingerprint`, `acknowledged: true` | Creates the first exact endpoint pin after checking the live candidate. |
| `profile.location` | `{}` | Recommended toolkit-private profile path. |
| `profile.create` | `destination`, `acknowledged: true` | Creates a blank, private profile at the exact toolkit path if absent. |
| `profile.inspect` | `{}` | Effective toolkit-private profile fields plus file identity and SHA-256. |
| `profile.edit` | `destination`, `changes`, `sha256`, `identity`, `acknowledged: true` | Validates and atomically saves the reviewed private profile. |
| `router.retire-review` | `key` | Review of an unused toolkit-managed key pair, public data and file identities. |
| `router.retire` | exact `review`, `acknowledged: true` | Retires the reviewed managed pair into private host storage. |

An A2 client ignores the added capabilities. A v0.006 client can use the
A2 operations and its existing profile when the evidence preference is off.
The protocol exposes no router reboot, revocation, arbitrary path browsing,
archive download, shell dispatch, deployment or restore entry point.

## v0.007 comparison, backup, scratch and artifacts

Protocol 1 baseline requirements are unchanged. Deployment comparison, diff,
plan and receipt inventory are additional read-only capabilities. The pinned
Ubuntu host resolves the repo, role and settings. The companion may supply a
mapped key, never a router path, checkout override or command.

| Operation | Exact params | Result or admission |
| --- | --- | --- |
| `deployment.compare` | `role` | Bounded mapped inventory and state for one configured role. |
| `deployment.diff` | `role`, `key` | Bounded UTF-8 diff for two present verified files. |
| `deployment.plan` | `role`, `mode`, `keys` | Exact immutable identity for a preview or bounded canonical selection on MAIN. |
| `deployment.list` | none | Private operation receipt IDs and terminal or incomplete state. |
| `deployment.backup` | `role`, `plan`, `reviewed` | Exact reviewed plan ID and independently verified private payloads. |
| `deployment.stage` | `role`, `plan`, `reviewed`, `backup` | Exact plan and verified receipt required. Unique owned scratch directory only. |
| `artifact.review` | `kind`, `selection`, `identity`, `acknowledged` | Session-bound private snapshot, with name, byte size and SHA-256. |
| `artifact.chunk` | `sha256`, `offset` | Next contiguous chunk of up to 512 KiB as Base64, bounded to 64 MiB total. |

Backup and stage require `--allow-deployment-write`, requested explicitly by
the companion via its profile. They are tracked as mutations and never
replayed. Artifact operations require `--allow-artifact-download`. Audit
selection is an exact eligible current inventory path and stat identity.
Evidence and backup selection is an exact scoped ID with an empty identity.
The client must explicitly acknowledge private transfer. The host holds at most
one bounded temporary snapshot per session. A new review replaces it. The
client verifies final size and digest before no-overwrite publication.
Old profiles keep both permissions disabled. Live activation, restore, audit
deletion and complete folder backup remain unavailable over the protocol.
See [comparison and staging](DEPLOYMENT.md).

## v0.008 documentation preview

An Ubuntu v0.008 session advertises `docs.preview` under protocol 1. The
operation takes exactly `{"branch":"test/rc3"}`. The server validates the
branch, selects its own checkout and reviews only the two tracked documentation
paths. It returns the checkout, review ID, original and candidate SHA-256
values, status and a zero-context diff of allowlisted lines. The request
accepts no path, selection override or write flag. Fixture creation is
native-only. Clients treat the operation as optional when negotiating with
older hosts. See [the CLI contract](CLI-REFERENCE.md#documentation-references).

## v0.009 saved Ubuntu router trust

With the existing explicit host-configuration permission, a server can offer
`router.pin-known-host`. Its exact parameters are `role`, `endpoint`,
`fingerprint` and `acknowledged` set to true. The Ubuntu account's
`~/.ssh/known_hosts` is the sole source for the reviewed exact endpoint
record. The operation has no network fallback, preserves existing pins and
is treated as a mutation with unknown-outcome handling. `router.targets`
can include a list of eligible saved fingerprints in `known_hosts`.
Older servers and clients can omit this capability and field.

## v0.013 companion router controls

The saved connection can separately request **Allow reviewed live file replacement
and restore** (`--allow-live-replacement`) and **Allow confirmed Router Actions
and MAIN settings saves** (`--allow-router-actions`). Older profiles default
both options to off. Backup and scratch staging keep their existing opt-in.
All router traffic starts on the pinned Ubuntu host. Node-only applies and
both sync modes dispatch through MAIN.

| Operations | Scope |
| --- | --- |
| `deployment.live-review`, `deployment.live-apply` | One pinned router, bounded mapped files and exact review ID. Original and candidate bytes are backed up and verified before applying. |
| `deployment.restore-review`, `deployment.restore` | Verified receipt for the selected pinned router, with a new review binding the selected originals and current router files. |
| `deployment.candidate-list`, `deployment.candidate-chunk` | Mapped checkout files or one client-selected file. Session memory only until reviewed backup. The client sends contiguous chunks of at most 32 KiB and verifies the final digest. The file limit is 2 MiB. |
| `router.logs`, `router.action-status` | Bounded fixed source log reads and exact action-token status. No arbitrary path or command parameter. |
| `router.action` | Confirmed fixed dispatch to the installed MAIN handler, bound to its pinned target. A submission is followed by read-only status checks. |
| `router.settings-review`, `router.settings-save` | MAIN-only, bounded supported settings, exact file review and a private copy on Ubuntu. Schema preview is read-only. |

A lost mutation result is unknown. Reconnect and inspect the comparison,
operation inventory or router logs. Sessions never replay a write.

## v0.014 checkout discovery

The optional read operation `workspace.discover` requires the existing
`--allow-config-write` session permission. The only parameter is `roots`,
a list of 1–12 trusted absolute Ubuntu directory names. The host rejects
filesystem root and traversal, skips links, examines up to 1024 immediate
entries per parent, and returns at most 100 unique MerVLAN Git roots.
Each row reports checkout and effective profile paths, branch, revision
and local/router driver presence. No file contents, general directory
listing, Git network operation or router probe is requested. Only use
trusted development folders. The permissions model trusts configuration
writers to select folders on this host.

The desktop rechecks the selected row before a confirmed `config.save`.
The existing session configuration change check and unknown outcome rules
apply. This is a cooperative check, not an atomic lock on Git or other
writers. Older sessions without discovery retain their existing settings UI.

## v0.015 tests and evidence review

`tests.list` accepts empty parameters. It reports checkout identity, focused
case names and digests. MerVLAN normally ignores dev-tools in Git, so the
host checks regular files inside the two fixed source directories.

`tests.run` requires `--allow-tests` and an acknowledged review of repository,
commit, test record and target. The server reconstructs the catalog before
dispatch. An Ubuntu test executes checkout code as the host account,
including dependencies in the working tree. This is a trusted-code
permission. A router selftest additionally requires an allowlisted case,
reviewed endpoint and pin, and identical driver SHA-256. There is no
free-form command, full gate, live-audit, reboot or wireless restart option.
Interrupted operations are never replayed automatically.

Capture review uses the existing artifact review and chunk capabilities.
The client verifies the complete transfer and reads regular members of the
outer capture and one level of uncompressed nested tar files without
extracting them to disk. A successful transfer does not change a partial
collection into a complete one.

## v0.016 test plans

The desktop sequences individual requests and stops on incomplete results.
`tests.suite` uses the existing tests permission. The reviewed catalog binds
the checkout, HEAD, runner, queue, collision registry and selected catalog
identities. The server validates structured mode, worker count, group names
and booleans. It does not accept a command string or log destination.
The suite has a two-hour limit with a separate response deadline.

`tests.restart` requires all three server options `--allow-tests`,
`--allow-router-collect` and `--allow-test-restarts`. It accepts a single
acknowledged review binding the checkout, HEAD, guard digest, exact pinned
endpoint and one fixed action. It never dispatches more than one interruption
per request. The client owns the automatic or per-action review flow and
evidence sequence. Each capture uses the existing collection permission.
Permission to review private files remains independent.

## v0.017 desktop operations

The optional profile field `allow_device_restarts` enables
`--allow-device-restarts` and the mutation `router.restart-group`.
The request contains an acknowledged structured plan with checkout,
HEAD, guard digest, action, pinned targets, mode, delay, seconds and early
completion. The server validates device uniqueness before scheduling.
Standalone restarts require no test permission. Collection and private
downloads remain independently permissioned. Single-device tests.restart
also accepts seconds and early together. Suite progress messages beginning
with `suite:` contain compact JSON counters. The final result includes
metrics. Collection returns aggregate finding counts when available.
The client builds private debugging packages from verified transfers.

## v0.018 inspection and deployment

The read-only operation `workspace.inspect` takes no parameters and requires
private artifact permission. The server selects the checkout and restricts
previews to mapped sources, README.md and docs/HELP.md. History shows up
to eight local commits. Each preview is limited to 96 KiB with 384 KiB
across the request. Untracked files expose eligible names only. Repositories
with configured Git clean/process filters are refused for this view.

The companion sequences existing reviewed operations for deployment,
optional MAIN sync, per-device hash checks, focused tests and evidence.
No new mutation capability is required. Each step retains its own gate.
The client never retries an uncertain mutation automatically.

## v0.019 compatibility and private logs

workspace.get adds optional compatibility notes and static check summaries.
tests.list includes the discovered group list. tests.suite validates selected
groups against the current runner on the host. A logged run may return
references to private console and runner parts. artifact.review with kind
suite needs artifact download permission, the exact part identifier and its
recorded SHA-256. Verified chunks are streamed into the client ZIP.
deployment.list includes receipt times, linked IDs, payload sizes and
checkout summaries where available. Restore still requires the existing
independent live review and exact confirmation.

## v0.021 application diagnostics

The optional hello field `log_session` is a fresh random 16-digit hex label.
Join client and Ubuntu request records by that label and the protocol request ID.
It grants no authority. Older peers can ignore the field.

- `logging.read` accepts only integer `hours` from 0 to 336. Zero requests
  preferences alone. The result contains level, session, events and a limited
  flag. The newest 1,000 structured events at most, within a 4 MiB budget,
  are returned in chronological order. These are account-level application
  diagnostics, potentially spanning multiple client sessions.
- `logging.set` accepts only integer `level` from 0 to 3 and requires
  `--allow-config-write`. It changes only the Ubuntu logging preference.
  A read-only session can inspect logs and cannot change that preference.
- Neither operation accepts a filename, command, raw log text or router target.
  Unsupported peers omit the capabilities. Log records exclude request
  parameters, response bodies, SSH stderr and user-provided operation names.
