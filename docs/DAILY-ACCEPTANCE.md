# v0.025 first-use checklist

This build has been exercised with simulated devices on Linux. Native Windows
and live device checks are still pending. Start with read-only checks and
keep a working fallback if available. Versions can share saved preferences
and host data. Close one before opening the other.

## Before the first job

1. Extract the source archive on Ubuntu and Windows. On Ubuntu run
   `sh tools.sh --version` in the extracted folder and confirm 0.025.
   If your extractor lost execute permissions, restore them for the launch
   scripts with `chmod u+x tools.sh launch-gui.sh`.
2. On Windows start **Launch-Windows.cmd**. After preparation, run
   **Check-Windows.cmd** for local diagnostics and **Test-Windows.cmd**
   for native fixtures. See the [Windows guide](WINDOWS-PORTABLE.md).
3. Edit the saved connection's Ubuntu toolkit directory. Verify the existing
   host identity and stop if it changed unexpectedly. Connect, check the
   dashboard branch and Compatibility report, then switch between two known
   checkouts and back. Verify the file comparison and test catalog follow
   the current checkout.
4. Check log follow and pause. Open existing evidence and its findings,
   compare a known baseline if available and verify a private debug ZIP.
   Store raw evidence privately. Inspect a large history and try search.
5. With no jobs in progress, interrupt a disposable client SSH session.
   After the loss is detected, use **Reconnect**. Verify the workspace,
   devices and history before proceeding. No job should restart by itself.

## Logging check

1. Open **Logging and support…**. Confirm local and host levels separately.
   A quiet level 1 session can have no recorded events.
2. On a matching pair with settings access, enable level 3 on both, inspect
   a workspace and refresh the log preview with Ubuntu included. Match
   at least one completed request by session and request number in both
   logs. Return both levels to 1 and reconnect to verify persistence.
3. Save a fresh support ZIP. Check that the selected events are present
   without SSH credentials, raw router logs or command lines. Review the
   [logging guide](LOGGING.md) before sharing.

## On a controlled test setup

- Start with one trusted local test, then review **Run All** with two
  workers, no snapshots and no recovery steps. Confirm the summary and logs.
- With recovery access available, try a single device with snapshots and
  confirmation enabled. Check the target, before and after evidence and
  recovery result. Qualify wireless restart and reboot separately before
  using automatic or multi-device plans.
- Follow the [deployment guide](DEPLOYMENT.md) for a reversible single-file
  replacement and restore. Verify the backup and file comparison at each
  step. Check node synchronization separately before enabling it by default.
- During a MAIN job, verify elapsed time, automatic log updates and blocked
  conflicting actions. Check the final result against device logs.

## If anything looks wrong

Stop submitting work. Inspect **Operation history → Needs review**, source
logs, device state and backups. Losing SSH cannot guarantee that a remote
operation stopped. Recheck a MAIN token where available. Mark reviewed
only after resolving the outcome. Save App diagnostics and record the
checkout, time and operation. To fall back, close the client, reopen your previous version
and point the connection back at the corresponding Ubuntu tools directory.
Switching app versions does not undo device changes.
