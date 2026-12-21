# v0.003-BC — local backend boundary

## Purpose and scope

Keep the accepted v0.002 GUI and operational engines. The GUI is a consumer of two small, injectable adapters. This checkpoint introduces neither a network service nor a remote permission boundary.

```
GUI (gui.py) --- LocalBackend (backend.py) --- core.py --- existing engines
   |
   +--- LocalDesktop (desktop.py) --- Qt file dialogs / desktop / window.ini
CLI (cli.py) --------------------------------- core.py --- existing engines
```

`Window()` still constructs the local adapters for normal Ubuntu use. A caller may supply both `backend=` and `desktop=`; supplying only one, or additional invocation overrides with supplied adapters, is refused. No default local fallback is taken in that case. `LocalBackend` binds repository and profile overrides at construction. The GUI holds saved configuration and a draft as before; operational methods resolve and validate through the original core. The CLI retains its direct use of the same core. No config migration or new runtime dependency.

## Operational adapter (Qt-free)

| Method | Contract |
|---|---|
| `load_config()` / `save_config(config)` | Existing validated private config; same schema. Save is explicit. |
| `configuration_paths()` | String paths for configuration and default data. |
| `workspace(config)` | `context` (unchanged core diagnostic structure, with hosts for GUI); `profile_available`, `overrides_active`, `archive_destination` presentation hints. |
| `profile_view(config)` / `edit_profile(config, changes, expected_sha256)` | Existing recognized fields and stale-edit guard; no private key reads. |
| `template_locations(repo)` / `create_profile_template(destination=None)` | Path suggestions, then explicitly requested template creation. |
| `browse_start(current='')` / `key_creation_start()` | Operational-host path suggestions only. |
| `generate_key(destination, acknowledged=False)` / `public_key(key)` | Existing local identity logic, no network enrollment. |
| `archive_preview(config, mode, privacy, last_directory='')` | Source, destination, policy exclusions, warning and Save As start; no file creation. |
| `archive_exists(filename)` | Existing UI overwrite preflight only; the engine remains authoritative. |
| `archive(config, mode, output, acknowledged=False, force=False, privacy='private', progress=None)` | Existing archive engine, explicit review, optional progress callback. |
| `verify_light(config, filename, privacy='private')` | Independent verifier, same policy contract. |
| `archive_parent(filename)` / `verification_start(filename=None)` | Operational-host path presentation; no archive read. |

All operational paths across the GUI boundary are strings, not local `Path` objects. Errors remain the original exceptions. A workspace hint is a snapshot, not an authorization or evidence of current file identity. Operations revalidate through the core. Context/result JSON is unchanged (the extra workspace hints are outside it). Calls do not imply router contact.

## Desktop adapter (Qt)

`preferences()` and `save_preferences(settings, geometry, last_directory)` manage client-local window state. `choose_directory`, `choose_file`, `choose_save_file`, and `open_folder` own path selection/presentation. The local adapter uses the existing Qt dialogs and explicitly prefers installed Thunar on XFCE for directory opening. `open_archive(parent, filename)` is a separate desktop action. A future remote adapter must display operational-host paths without feeding them into native Windows filesystem dialogs. The client connection identity chooser is a separate local concern. No automatic archive downloads.

## Deferred decisions and limitations

- This is not a wire protocol or an RPC dispatcher. Do not publish arbitrary `LocalBackend` methods as remote operations. Review an explicit allowlist, capability/version checks, input bounds, trust and authorization before any transport.
- The GUI still uses synchronous calls for short local actions and the existing QThread worker for longer ones. Before introducing a network adapter, establish bounded asynchronous calls, disconnect semantics, and clear unknown outcomes; do not retry mutations automatically. The local adapter contract is not a claim of multi-client safety.
- A passed native acceptance. B/C changes local desktop opening and introduces audit inventory and selected-only deletion. The B/C native GUI tests and real OpenSSH key generation remain outstanding. No automatic retention.
- D and Windows packaging are later. No SSH remote session, daemon, listener, remote file transfer, router operations, deployment, or MerVLAN production edits in B/C.

## B/C extension

`LocalBackend.list_audits(config, extra_directory=None)` returns JSON-compatible `entries`, `locations`, `warnings` and `bytes`. Entries carry operational-host path, name, directory, mode, privacy (including `unknown`), size, UTC modification time, stat identity, deletion eligibility and reason. The GUI makes no direct path or archive membership decisions. `LocalBackend.delete_audits(config, selections, acknowledged=False)` consumes explicitly reviewed path/identity pairs and returns status, deleted, failures and not_attempted. Both terminal interfaces consume the same Qt-free implementation in `audit_library.py`. The identity is a stale-selection guard, not a credential, content digest or remote capability. Paths are not shell commands. The inventory is nonrecursive; only configured archive locations authorize local deletion, and browse-only directories permit no deletion. See README for cooperative concurrency limitations. Do not expose these methods indiscriminately to remote callers. The GUI uses a worker for inventory and mutation, and refreshes the inventory after operations. `LocalDesktop.open_archive` is distinct from `open_folder`.

## D extension (current)

`remote_session.py` wraps a deliberately small allowlist of existing LocalBackend operations with protocol 1 over stdin/stdout. See `REMOTE-PROTOCOL.md`. The GUI, desktop adapter, LocalBackend and core remain unchanged. No arbitrary method export. Both Ubuntu and Windows remote clients will consume the same future remote backend and GUI; Ubuntu is the first remote qualification target. D does not introduce a GUI connection manager or SSH transport client. The original deferred notes above describe B/C, not D.

## A extension

`RemoteBackend` in `remote_client.py` consumes protocol 1 with a pinned OpenSSH session; the local GUI and local backend remain unchanged. See `CLIENT-SETUP.md`. It exposes `connect`, `load_config`, `workspace`, `list_audits`, `verify_light`, `create_audit`, `close`, capabilities/state/busy/diagnostics. These narrower signatures do not pretend remote configuration, filesystem and mutation operations are locally available. B must add a capability-aware shared GUI adapter, all remote calls on a worker, client-local identity dialog, no native filesystem fallback, and no server-side key access beyond explicitly reviewed later capabilities. Ubuntu remote first, Windows remote same code.

## v0.004-B — shared desktop adapter

`Window(backend=RemoteGuiBackend, desktop=RemoteDesktop)` consumes cached configuration fetched at connection time, and server workspace/inventory through workers. `RemoteGuiBackend` is a narrow facade around `remote_client.RemoteBackend`, not a new protocol implementation. Explicit `remote_mode=True` selects capability-aware controls; local adapters remain the default. No server path is passed to native client file dialogs. Remote verification binds a current inventory path/identity/policy. Remote creation uses reviewed repo/HEAD, the server-owned destination and negotiated capability; never overwrites or retries unknown results. Disconnected clients disable network operations, and remote close waits for the worker and closes SSH. Client preferences and connection data remain client-local. The protocol is unchanged, and no new mutation is exposed. Future additions require separate server capability, backend and UI qualification. Ubuntu remote first; same adapter for Windows after native platform qualification.

## v0.004-B-R1 — workspace lifecycle

`WorkspaceController` owns the chooser, one visible main window and a pending transition. The existing `Window` owns its worker and the normal asynchronous SSH shutdown; it emits `workspace_closed` only on accepted close, after the remote adapter is closed. The controller queues the next window after the close event. No workspace transition while a worker is active; a successful SSH connection is required before replacing the old workspace. Cancellation/failure preserves the old view. Newly constructed windows use the appropriate existing adapters, independent preferences and fresh context/inventory. No remote/local data fallback or new operation dispatch. Two idle sessions may briefly coexist during a remote-server switch, not two active windows. A UI construction error returns to the chooser and disposes any newly acquired adapter. `ConnectionDialog.worker_finished` must not shadow Qt's virtual `done(int)` method. No new protocol, trust, server capability or archive changes. Native Ubuntu lifecycle tests pending; Windows remote-only mode is a UI guard, not a Windows qualification claim.

## v0.004-B-R2 — saved-workspace selection

`SavedWorkspaceDialog` selects a validated saved profile and invokes the existing `RemoteGuiBackend.connect` in a worker. It reloads and compares the reviewed profile before connecting, refuses unpinned profiles, and passes the acquired adapter to the unchanged workspace controller. `ConnectionDialog` remains the detailed editor and onboarding wizard. The worker-result callback is named `worker_result`, never `result` or `done`, to preserve QDialog's own lifecycle methods. Failed connection leaves the chooser open and existing workspace intact. No session caching, new transport, protocol, permissions or operational dispatch.

## v0.004-C — scoped parity qualification

`parity_check.py` is a maintainer-only read-only qualification helper (not a new server capability). It compares direct native snapshots and a saved literal loopback SSH profile, forces read-only session capability without saving changes, and checks configuration, workspace, archive inventory, warning-free discovery and graceful closure. Environment/version/install-path differences and intentional deletion eligibility differences are excluded from equality; remote deletion refusal is checked separately. Local snapshots before and after the remote operation detect observed drift and report UNSTABLE, not PASS. This is not a transactional snapshot or proof of multi-client safety. The comparison is restricted to the same operational host; an arbitrary remote machine is not comparable. The helper does not create, verify or delete user archives. Fixture tests cover real local-pipe archive creation and cross-backend verification. No change to the GUI, server protocol, SSH transport, or operational engines in C. Remote configuration edits, key lifecycle, archive download/deletion, complete backups and router operations remain unavailable through protocol 1.

## D1 — Windows launch boundary

Windows entry points always use the existing shared remote GUI; native CLI/GUI operations and headless server entry point are refused on Windows. The desktop adapter uses the bundled Service Link icon with a Qt fallback. Windows OpenSSH subprocesses run without a console window; strict host pinning, request bounds and protocol semantics are unchanged. Linux operational core remains authoritative. No new remote capability, service, installer or autostart. See WINDOWS-PORTABLE.md for actual native build and qualification requirements.

## v0.005-A1 — router identity guide (read-only remote)

`LocalBackend.router_identity_guide(config, key=None)` uses `router_identity.py` on the operational host. Native explicit path selection is supported; otherwise resolve the configured profile through the existing context resolver. The result is public-only metadata and manual ASUS guidance. `ssh-keygen -y` derives the public key without prompting; a mismatching sidecar refuses, unavailable correspondence is labeled, and a missing sidecar can be derived without writing. `RemoteGuiBackend.router_identity_guide(config, key=None)` refuses any path argument and requires the optional `router.identity-guide` capability. The remote operation has an empty parameter object and uses only the server-owned snapshot. Existing clients can ignore the capability; new clients accept old servers and disable the button. The GUI shows the guide through the normal worker; it never reads private or operational-host files itself. Router transport, remote key writes, deletion and automatic enrollment remain disabled. See ROUTER-ONBOARDING.md.

## v0.005-A2 — host configuration and managed identity

The shared GUI invokes host config save, generated identity selection/list, and
generation through worker-backed RemoteGuiBackend methods. No Windows/native
filesystem fallback for remote paths. Native configuration behavior is retained.
Server config writes are explicit opt-in, exact schema, and go only to the
existing atomic config writer. A generated key is not active until Save
configuration. Remote guide always resolves the saved host identity; the
generation result can present a new unsaved key directly. A successful guide
sets an explicit terminal status; correspondence is not router authentication.
Existing router profile contents, prior keys, client SSH pins and client key
storage are not modified. See A2 protocol extension and qualification.

## v0.006 — shared router diagnostics

`router_transport.py` resolves the effective data-only profile, stores private
endpoint pins and builds fixed verified SSH invocations. `diagnostics.py`
calls the retained shell collector through a host-internal adapter and owns the
private evidence inventory. The same LocalBackend entry points serve the CLI,
Qt workspace and narrow protocol. The shared Qt window calls the remote
adapter for Ubuntu operations and the desktop adapter to open a local folder.
The connection editor owns client-local identity setup and manual revocation
guidance. Read-only device access and explicit host evidence writes have
separate protocol capabilities.

## v0.007 comparison and staging

The shared window uses `compare_deployment`, `diff_deployment`,
`plan_deployment`, `backup_deployment`, `stage_deployment` and
`list_deployment_operations` on its adapter. Local backend execution and
companion protocol dispatch use the same host implementation. Remote results
contain server-owned paths for review. The companion can request a scoped
artifact snapshot through `review_download`, select a client-local destination
through its desktop adapter, and call `download_artifact` from the worker.
[Deployment workflow](DEPLOYMENT.md) · [Protocol](REMOTE-PROTOCOL.md)

## v0.008 release preparation

`preview_docs(config, branch)` returns a read-only review for the selected
Ubuntu checkout through the native or companion adapter. Only the native
adapter provides `apply_docs_fixture(config, branch, reviewed)`, which
rechecks the exact review and publishes a private two-document ZIP separately
from the checkout. The GUI displays the review through a worker and asks for
confirmation inside the diff dialog. [Command and result contract](CLI-REFERENCE.md#documentation-references)
