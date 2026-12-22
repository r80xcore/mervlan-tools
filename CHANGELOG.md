# Changes

## v0.025

- Allow existing settings/lib_owner_lock.sh copies to be replaced on MAIN
  and nodes. The pinned standalone Repair guard handles its own locking.
- Explain which live replacement check failed. Version headers remain optional.

## v0.024

- Files & Deploy now lists the optional router selftest when present in the
  workspace, including Git-ignored copies. Existing MAIN and node copies
  can be backed up, replaced, verified and restored without running the test.

## v0.023

- Fixed staging on ASUS routers with non-sticky, root-owned `/tmp`.
- Staging creates a missing private scratch folder and verifies it on each
  request. Refusals identify directory, ownership, metadata or space issues.
- Update the Ubuntu toolkit path and reconnect before retrying deployment.

## v0.022

- Service Link now identifies the Windows application, portable EXE, Ubuntu
  desktop windows, shortcuts and autostart entries.
- The [editable SVG](mervlan_tools/assets/service-link.svg) and [build instructions](mervlan_tools/assets/README.md) are included.

## v0.021

First repository candidate for the desktop toolkit. Includes deployment,
testing, evidence review and read-only Git inspection.

- Separate Windows and Ubuntu logging preferences default to errors and warnings.
- Correlated SSH request IDs, application interruption tracking and support ZIP previews.
- New profiles select trusted checkout folders explicitly. Saved folders still work.
- Removed the obsolete launcher and historical acceptance checklists from the source distribution.
