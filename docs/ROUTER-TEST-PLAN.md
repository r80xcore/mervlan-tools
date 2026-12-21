# Test workflow in v0.021

## Choose tests

Check one or more tests in the shared Ubuntu and Windows desktop. Filters
preserve checked cases. Select **Run selected** to run them sequentially.
The host checks the checkout and selected script identities again before
each case. The first failure, unknown result or skip stops the sequence.
The focused limit is 180 seconds per case. Ubuntu tests run on the host.
Router tests use the installed runtime and require a matching installed
driver on the pinned device. Retained selftest directories appear in the
output. Inspect them before deciding on cleanup.

**Run All** invokes the selected checkout's Ubuntu runner separately from
checked cases. It never requests the router's broad selftest gate. Device
options on the page apply to the plan, so review the target before starting.

| Setting | Effect |
| --- | --- |
| Workers | Sends `--q=1` through `--q=20`. The maintained queue handles collisions. |
| Groups | Sends repeated `--group GROUP` flags for the union. Empty selects all. |
| Rerun last failures | Sends `--rerun` using this checkout directory's last logged suite. |
| Check metadata only | Sends `--check-metadata` alone. Disable restart options first. |
| Output | Automatic `--plain` for desktop progress. Failures only filters saved results. |
| Skip runner log | Sends `--nolog` and leaves the previous log available. |

The full runner gets up to two hours. Keep Node.js, Python 3 and the
checkout's queue and collision registry available. The latest runner log is
private on Ubuntu under `test-runs/<checkout-path-hash>/latest.log` in the
configured data folder. A logged run replaces that checkout's log. The
desktop shows progress and the final 256 KiB of runner output, with a
12,000-line display limit for the full plan. A filtered or metadata run is
not full qualification. **Stop after step** lets the current operation finish
and attempts final evidence when applicable. It does not kill a running suite.

## Add evidence or interruptions

Router tests and interruptions require evidence collection. For Ubuntu-only
testing, check **Before / after evidence** to include a device. Choose one
pinned endpoint. Set the companion operation timeout above the 240-second
collection limit. **Review evidence** on a companion additionally requires
private artifact download permission.

1. Review the checkout, target and plan. Confirm a known-good management
   path and physical recovery access. Use a wired management path for
   wireless tests. Never start overlapping work on the same device.
2. Collect a private baseline. An incomplete baseline stops the plan.
3. Run the tests once and collect a second capture even on test failure.
4. If selected, restart wireless and collect again after recovery. If
   selected, reboot next and collect again. Each preceding capture serves
   as the next baseline. Select **Repeat router tests** to rerun checked router cases after each recovery, before its capture. Ubuntu cases run once.
5. Review the captures by stage in Tests. Diagnostics also lists them by
   shared run ID. No automatic evidence removal occurs.

**Confirm each restart** pauses before each interruption. **Automatic**
authorizes the selected interruptions in the initial review. Neither mode
retries a dispatch. Failed, uncertain or incomplete steps block subsequent
interruptions. If the Ubuntu connection drops, final evidence may be
unavailable. Reconnect and inspect existing captures before another run.

## Recovery limits

Live stages require the matching installed MerVLAN guard, sha256sum,
boot ID, bridge membership data and an idle, clear DHCP Hold state.
The development guard is armed in fail-closed mode for 600 seconds. On
expiry it may run manager recovery and re-enforce DHCP Hold. It lives in
volatile storage and cannot provide protection across a reboot. Physical
recovery remains necessary if management does not return.

The host checks pinned SSH, boot ID, bridge membership, locks and the
MerVLAN DHCP Hold audit. Wireless requires command completion and the same
boot ID. Reboot requires a different boot ID. Three consecutive stable
checks are required. The wireless guard is disarmed only after stable
checks with the reviewed deadline still in effect. Recovery polling is
bounded to 420 seconds for wireless and 900 seconds for reboot.

Treat unknown outcomes as possibly dispatched. Inspect the live guard,
recovery history, logs, network state and connectivity before another
action. Verify actual wireless clients, intended VLAN placement, MAC Shield,
and application behavior separately. Host checks cannot certify those.

## v0.021 recovery and evidence

To check recovery alone, clear the test selection, choose wireless restart
or reboot and use **Check recovery**. The Tests page always captures a starting
snapshot and one after each interruption. The after-tests capture only
applies when cases or a suite ran. Shared **Recovery settings** set separate
wireless and reboot windows. Disable early completion to keep checking for
the whole window. A timeout does not send another command.

**Router Actions → Device actions** runs without a test plan. Enable
**Allow confirmed device restarts in Router Actions** in a companion
connection. Load and check pinned devices or select all. Sequential waits
for each recovery and stops on failure. Staggered starts preflight at the
chosen intervals and can overlap recovery. Simultaneous waits for all
preflights before releasing the group together. Commands can reach devices
at different times. Losing MAIN can cut off nodes and the companion.
Use independent wired management. One confirmation covers the entire group.
Already dispatched actions cannot be cancelled. Optional evidence covers
each selected device before and after the group.

Every collection attempts analysis on Ubuntu. Collection success means
the data was collected. Findings can still require attention. Open
**Diagnostics → List evidence → Review capture**. Double-click a finding
to inspect its source. Log matches may be historical. Reanalyse rescans the
loaded snapshot. The analyser samples up to 5,000 lines per supported log
from the first 4 MiB and retains up to 30 distinct signals per log.

Select a device in a complete capture and use **Mark known good** after
independent verification. The local profile stores a reference and report
digest for the device role, address, port and available host pin. Keep the
capture on Ubuntu. Compare against that baseline or choose another capture
in history. Tests opens later stages against the preceding capture. With
artifact access, runs also save comparison results locally. Missing data
cannot demonstrate recovery. Verify VLAN placement and actual client access.

**Tests → History** reopens completed test and device runs. Private JSON
records live beside the desktop preferences in a .runs directory. **Debug
ZIP** exports recorded output, retained full suite logs when available,
steps, raw evidence tar files, findings, comparisons, applicable current
known-good captures and SHA256SUMS. Export requires access to the original
captures. A missing or changed reference can prevent export. Recheck the
baseline before replacing it. The ZIP is unencrypted and may contain
sensitive settings, client addresses and logs. Review before sharing.

## Reusing a plan

Check cases and choose evidence, interruptions, repetition and confirmation
mode. Use **Save as…** in Tests. Loading a profile clears the device selection.
Check the active checkout, choose the intended pinned endpoint and review
again. Recovery time limits remain shared client settings. Missing cases
leave the current selection unchanged. Profiles follow case names and use
the current catalog's hashes.

Use **Run All → Save as…** for independent worker, group, mode and logging
presets. The last confirmed worker count is remembered by checkout path.
The runner's static valid_group list supplies supported group names when
recognized. A legacy runner falls back to the known group list. Suite
arguments are revalidated on Ubuntu. Any saved group missing from the
current list prevents loading that preset.

Unless logging is disabled, Ubuntu keeps the complete console stream and
the runner's latest.log when freshly written. Full exports use independently
verified private parts of at most 64 MiB each. The on-screen tail stays
bounded at 256 KiB. **Skip runner log and full log retention** leaves the
previous rerun log intact. A retention problem is reported separately from
the test verdict. Existing v0.018 runs cannot acquire missing historical
output retroactively.
