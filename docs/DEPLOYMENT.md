# Deploying from v0.027

1. Load devices, select a pinned target and compare. **Modified and
   missing** is the default view. **Select modified** selects visible
   content changes. Hidden checks persist until cleared. Check the count
   and complete path list in the confirmation. Review new files and their installation modes. Double-click an eligible file for a text comparison.
2. **Include modes** shows permission differences too. The tooltip lists
   installation, checkout and router modes. Matching bytes can have
   different modes. Replacement preserves router permissions and ownership.
   No automatic permission repair is performed.
3. **Sync to nodes** is optional. Its preference is remembered by checkout
   path and desktop profile. It is offered for mapped node runtime files
   on MAIN with configured nodes and router action permission. Web-only
   changes stay on MAIN. Review each plan before dispatch.
4. **Choose tests** opens Tests. Check cases there, then return to Files &
   Deploy and enable **Run checked tests**. This runs the cases once against
   the deployment target or Ubuntu. Run All and interruption settings stay
   on Tests. Router cases include evidence. Otherwise **Before / after
   evidence** is optional. Snapshots bracket the entire workflow on the
   deployment target. A failed initial collection prevents replacement.
5. The host backs up, replaces and verifies files. Only verified replacement
   can trigger sync. MerVLAN performs its full runtime and settings sync
   to the nodes configured on MAIN. The toolkit node list is for independent
   readback. The app waits up to five minutes for a matching completion
   token and then checks selected runtime file hashes on pinned toolkit
   nodes. This cannot verify every setting or an unlisted node. Unverified
   results stop tests. A later failure does not roll back verified replacement.
6. Final evidence and a refreshed comparison are attempted after replacement,
   including uncertain outcomes. Keep private result records and exports
   secure. Inspect **History**, **Backups** and **Logs** before retrying.
   Sync alone can be started from Router Actions after reviewing device state.
   Never assume an interrupted operation failed to dispatch.

## Migrate MAIN settings

Use v0.027 on the desktop and Ubuntu companion. Enable live replacement for
deployment and Router Actions for editing or settings sync. Load MAIN in
**Files & Deploy** and compare. Select `settings/settings.json` alone or
with runtime files. Double-click to review key names. The comparison uses
the merged candidate, so identical settings appear under **All files**.

The toolkit implements the section and key matching used by MerVLAN
Update in Python. It retains compatible live values, adds new defaults
and takes descriptions from the checkout. Standalone deployment preserves
detected hardware and backup slots because it does not rerun discovery.
Review removed keys carefully. Incompatible types stop migration. Use
**Router Actions → Preview settings migration** to inspect conflicts.
The template cannot be substituted with a raw alternate file.

**Replace checked files** reviews the whole batch. Ubuntu backs up the
originals and candidates, then deploys runtime files first. Settings use
a separate MAIN transaction that checks the WebUI link and runs the
installed JSON validator. A later failure leaves verified changes in place.
Use **Restore from backup** to restore unchanged deployed candidates.

With settings selected, **Sync settings only** replaces the full sync
option. It is opt-in. After verification MAIN runs its settings-only
action for its configured nodes. The toolkit reports MAIN's completion
status. It does not independently verify every node setting or run Apply.
Use Router Actions for a separate full runtime sync when needed.

## Edit MAIN settings

Open **Router Actions → Edit MAIN settings**. Search by section or key and
double-click a value. Array fields use JSON and preserve their existing
shape. MAIN identity and descriptive metadata are protected. Hardware
discovery can overwrite manual hardware edits. Review network, SSH and
VLAN changes carefully because valid JSON can still break connectivity.
Save optionally distributes settings after MAIN verification. Editor
backups appear under **Restore from backup** in Files & Deploy.

## Create missing files

Select a missing checkout file on MAIN or a node, including zero-byte
files. The parent must already exist and be accessible without symlinks.
In addition to mapped files, the live comparison recognizes new direct
`.sh` files in `functions`, `settings` and `templates`, plus `.html`,
`.css` and `.js` files in `www`. Use letters, digits, underscores and
hyphens for new basenames. Tracked and non-ignored untracked entries are
supported. Extra paths outside the mapping are creation-only.

Review sizes and modes. The router uses a same-filesystem hard link to
publish without overwriting a competing file. Filesystems without hard
link support cannot create these files. Backups record absence. Restore
leaves new files in place. Settings migration requires an existing MAIN
original.

## Updating the optional router selftest

If the workspace contains `dev-tools/tests/router/mervlan_selftest.sh`,
choose **Compare** and search for `selftest`. Use **All files** to see
identical copies. This exact path is eligible even when Git ignores it.
Review local edits before deploying. Other dev-tools files remain excluded.

The script is deployed to
`/jffs/addons/mervlan/dev-tools/tests/router/mervlan_selftest.sh` on the
selected MAIN or node. Replacement preserves permissions and does not run
the test. Use the normal backup and restore controls. If you also select
node sync, the installed MerVLAN sync script controls propagation.

## Advanced comparison and scratch staging


In **Files & Deploy**, click **Load devices**, then choose
MAIN or a configured NODE in the **Device** selector above the file filter.
**Compare** requires an independently verified pin. Use
**Diagnostics** to manage trust. Search by file or status, select a file for
a bounded text diff, or check eligible files for review. The tooltip shows the
destination and both SHA-256 digests when available. Transport failures show
**unknown**. Missing files require a response from the pinned device about a
path under an accessible real parent directory. Symlinked paths, including
public aliases whose layout cannot be verified, are protected.

Canonical files are mapped beneath `/jffs/addons/mervlan/`. The installer
copies `www/index.html` to the separate served path
`/www/user/mervlan/index.html`. Use the separate **public/index.html** entry
for a preview plan. Only pinned MAIN can create a plan, because the production
maintenance workflow projects nodes from MAIN. Canonical scratch plans use the approved runtime mapping, exact source
hashes and complete original metadata or confirmed absence. The separate
public preview workflow still requires its qualified maintenance manifest. Comparison can show matching content with unknown metadata
on routers that lack a compatible `stat`. Such rows cannot enter a plan.

A plan binds the checkout, branch, HEAD, mode, ordered paths, source bytes,
target role and fingerprint, and current router file state. Use its exact ID
to authorize a private backup. A backup captures both candidate and original
bytes, independently verifies them against reviewed digests, and records
confirmed absent originals. Backups and staging records are stored in the
private data directory under `deployment-operations`. The complete folder
backup on the Backups page is a separate operation.

## Native or companion CLI

Native commands use the configured Ubuntu workspace. For companion commands,
use `sh tools.sh remote deployment ACTION CONNECTION` followed by the same
action arguments. Use the reviewed plan ID printed in the plan JSON as the
value of `PLAN_ID` and the verified backup receipt ID as `BACKUP_ID`.

```sh
sh tools.sh deployment compare --role MAIN
sh tools.sh deployment diff --role MAIN public/index.html
sh tools.sh deployment plan --role MAIN --mode preview public/index.html > plan.json
sh tools.sh deployment backup --role MAIN --plan plan.json --reviewed "$PLAN_ID"
sh tools.sh deployment stage --role MAIN --plan plan.json --reviewed "$PLAN_ID" --backup "$BACKUP_ID"
sh tools.sh deployment list
```

Staging revalidates the plan and verifies the backup before writing a unique
scratch directory. It accepts a real root-owned `/tmp` with owner access, including
ASUS mode `0777` and Linux mode `1777`. The first staging request creates
`/tmp/mervlan-tools` privately if absent. Existing directories must be real,
owned by the authenticated account and mode `0700`. The toolkit never changes
permissions on existing directories. Each SSH request enters the directory,
checks its ownership, mode and physical location via `/proc/self/cwd`, and
uses relative staging paths so a rename cannot redirect a write.
The router must provide numeric metadata, readlink and sufficient free space
including a 128 KiB reserve. It records intended paths before SSH writes, uses exclusive
file creation, and verifies content and metadata by readback. The stage inputs
are limited to 12 files and 4 MiB including original and candidate content,
with a 2 MiB limit per file. Staged scratch files remain available for review.
An interrupted write returns an unknown result where possible. Reconnect and
inspect the operation inventory before deciding how to proceed. No request is
replayed automatically.

## Recover selected files after a failed node boot

Use v0.027 on both ends. In **Files & Deploy**, compare the pinned node,
select any subset of the following checkout files, clear test follow-ups
and choose **Replace checked files**.

- `functions/mervlan_boot_wrap.sh`
- `settings/lib_owner_lock.sh`
- `settings/lib_update_state.sh`

A separate recovery confirmation appears only when the shield and parent
PIDs are both absent, the recorded start is at least ten minutes old and
the private records match a pending owner-active handoff. Verify the device
and selected files before accepting the normal replacement review. Alternate
uploads and sync are unavailable during recovery. The same confirmation
applies to restoring selected originals from backup while the failure remains.

The tool binds the review to this boot and these records. It rechecks
them during admission and before each rename. Other runtime, DHCP, process,
transaction and ownership checks still apply. The selected files change
individually. If interrupted, inspect the receipt and compare again.
No markers are removed, no services are started and the node is not rebooted.
A verified transfer does not prove that the next boot will succeed.

## Replace and restore live files

1. Load devices and compare one pinned router. Check eligible checkout files and
   select **Replace checked files…**. The served index is a separate MAIN
   destination. Its default candidate is the checkout's `www/index.html`.
   **Select different file…** is available for one checked destination. Remote
   workspaces offer the Ubuntu checkout and This computer. Native Ubuntu uses
   the local file picker.
2. Review and confirm the exact paths, current and candidate identities, and
   the target. The toolkit backs up and verifies the originals and candidates,
   stages the candidate bytes, then checks the exact installed standalone
   Repair admission code and JSON dependency. Admission checks existing
   runtime and maintenance ownership. The toolkit preserves live permissions
   and numeric ownership, stages same-filesystem sibling files, validates
   shell syntax, and verifies the publication after rename.
3. For rollback, select **Restore from backup…** and choose the
   original-file backup ID. The review identifies paths that already contain
   the original, paths that still match the replacement and can be restored,
   and conflicts. Select the originals to restore from the eligible paths.
   Confirmation backs up the current replacement files before restoring the
   selected originals.

Comparison uses numeric `ls -lnd` metadata when `stat` is unavailable.
The fixed served path is resolved only to a MerVLAN WebUI directory already
recognized by the retained deployment workflow. The comparison and write
rechecks bind that physical path. Live deployment and restore use the same private
staging checks described above. Missing host trust, unsupported
installed dependency identities, unverifiable paths and active MerVLAN
maintenance can block the operation. The native adapter is pinned to the
reference `pre_v0.53.30-main` Repair bootstrap and JSON library. Native
firmware execution of this adapter remains unqualified.

Multi-file replacement commits an exact file at a time under one
maintenance owner. A lost or ambiguous result records a private receipt
with any verified paths. Recompare and inspect the backup before any new
request. The toolkit performs no automatic retry. Protected installer and maintenance dependencies stay outside
the live workflow. Full package
changes use the existing Update workflow. The companion CLI and GUI retain
their comparison, backup and scratch capabilities.

Native CLI live commands are available for automation. Audit the plan or
restore JSON before using its exact review ID.

```sh
./tools.sh deployment apply --plan plan.json --reviewed "$PLAN_ID"
./tools.sh deployment restore --backup "$BACKUP_ID"
./tools.sh deployment restore --backup "$BACKUP_ID" --reviewed "$RESTORE_ID"
```

Use the same repeated `--file KEY` arguments for the review and confirmed
restore when selecting a subset.

Exit 0 reports a verified result, 3 reports refusal, 4 reports a live outcome
that could not be verified and 1 reports other failures such as staging.

## Download private artifacts

A companion connection can request private artifact access in its saved profile.
Select an audit, evidence capture, or verified deployment backup. Review the
name, size, and SHA-256 before choosing a client-local destination. Transfers
verify downloaded bytes and refuse to replace an existing file. Evidence and
deployment backups are transferred as bounded tar files. Keep them private.

The first CLI call reviews the artifact. Repeat with the returned digest and
`--expect-sha256` to save it. For audit downloads, use the exact inventory path
and add `--identity` with its listed identity. Evidence and backup selections
use the exact capture or backup ID.

```sh
sh tools.sh remote download CONNECTION backup "$BACKUP_ID" local-backup.tar --ack-private
sh tools.sh remote download CONNECTION backup "$BACKUP_ID" local-backup.tar --ack-private --expect-sha256 "$DIGEST"
```

## Checked-file replacement rehearsal

Native Ubuntu can load checkout files without contacting a router. Check
canonical paths, then select **Test replacement on local copies…** under **Fixture test**. Choose No
for MAIN only, or Yes to include every configured node role for the eligible
files. The review shows MAIN-only paths. All backups and replacements run in
disposable fixture directories. [Walkthrough](DAILY-ACCEPTANCE.md)

## Recovering original-file evidence

Native Ubuntu can verify and display the original-file members of a reviewed
deployment backup with **Backups → Review original-file backup…** or
`./tools.sh deployment originals BACKUP_ID`. Each member names the exact
destination, original before-image metadata, and the private copy if one
exists. Backup review makes no router contact. Live restore uses the separate reviewed workflow above.
Use the replacement rehearsal's restore option to test exact readback on
disposable files, including the public HTML destination.

## Reviewing history and restoring files

Use **Backups → Load devices for restore** before reviewing deployment
receipts. Search the deployment list by file, revision, receipt or note.
Stars and notes belong to the client profile. Starring does not change host
storage or delete older records. Payload sizes describe recorded file bytes,
excluding metadata and filesystem overhead.

Review restore compares current hashes and sizes against the saved candidate
and original. Files already original or changed independently stay excluded.
Only checked eligible files proceed to a fresh review and confirmation.
After interrupted sync, **Operation history → Needs review** may offer a
read-only MAIN token check. A completed sync does not establish that later
verification, tests or evidence completed. Inspect these separately.
