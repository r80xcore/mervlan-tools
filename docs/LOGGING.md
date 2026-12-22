# Application logging in v0.026

Open **Logging and support…** from the SSH chooser, startup chooser or
workspace sidebar. You can review local logs even when SSH is unavailable.
The app never uploads a support ZIP.

| Level | What gets recorded |
| --- | --- |
| 0 · Off | No new application events. Existing records remain available. |
| 1 · Errors and warnings | Default. Failures, refusals, detected lost sessions, Python exceptions and warnings, Qt warning and error signals, observed stalls and abnormal exits. |
| 2 · Activity | Adds starts, exits, background jobs, test stages, action status, SSH completions and timings. |
| 3 · Debug | Adds request starts, navigation, progress sizes, polling, log arrival, pause state, content changes and display counts. |

Levels apply to future events. Level 1 can be empty during successful use.
Ordinary operation history, evidence collection, suite logs and backups are
independent. Turning application logging off leaves those features active.

## Set the two levels

- **Apply locally** saves the desktop account's level and event limit.
  Windows and Ubuntu have separate stores. Ubuntu desktop, CLI and SSH
  sessions under the same Ubuntu account share its preference.
- For a connected Ubuntu host, choose **Read level**. Select the level and
  choose **Apply on host**. Changing it remotely requires **Allow config
  write** in the saved connection and a fresh connection. This permission
  also enables other configuration operations. To keep SSH read-only,
  set the level from a local Ubuntu desktop under the same account.
- A matching read-only connection can preview the host account's application
  logs. Older hosts without the logging capability still permit local logging.

## Report a problem

1. Record the approximate time, time zone, screen, expected outcome and what
   happened. If the operation could have changed a router, check **Operation
   history** before retrying. Never repeat a disruptive operation just to
   obtain a log.
2. For a safely repeatable issue, choose 3 on both computers, reproduce once
   and return both to 1. For a crash, reopen the app to record an interrupted
   session. For an SSH outage, save local logs first.
3. Choose **Last 24 hours** or **Last 7 days**. Select **Include Ubuntu host**
   when connected and idle. Choose **Refresh preview**. Current and previous
   logged desktop session filters are local only. Each source contributes up
   to its newest 1,000 events in the selected window. The host response also
   has a 4 MiB limit. Export promptly during verbose runs.
4. Review the preview and choose **Save support ZIP…** with a new filename.
   The ZIP contains client.jsonl, ubuntu.jsonl when host events are present,
   and a short guide. Each line is a JSON event with UTC time. Match SSH
   records by session plus request number. Use process and job for desktop
   activity. Stack entries show module, line and function.
5. For environment issues, also send the **App diagnostics** JSON. On
   Windows use **Check-Windows.cmd** after setup if the UI will not open.

Events use structured fields. They omit raw error text, arguments, free-form
input, command output, source lines, frame locals, device addresses, paths
and router captures. Versions, timestamps, exception types and activity
patterns can still be sensitive. A **Debug ZIP** from History is a separate
private artifact that can include raw evidence. Review it separately.

## Storage and limits

The local SQLite database is in the current account's diagnostics directory.

- Windows uses `%LOCALAPPDATA%\mervlan-tools\diagnostics`.
- Ubuntu uses `$XDG_STATE_HOME/mervlan-tools/diagnostics` or
  `~/.local/state/mervlan-tools/diagnostics`.

The default limit is 16,000 events per account. The local selector also
offers 2,000 or 8,000. Lowering it expires older events on the next write.
Queries cover up to 14 days. The logger prunes older events periodically
when writing and reuses database space. A database page ceiling can evict
older records sooner. This is retention management, not secure erasure.

A watchdog flags a missed desktop heartbeat after roughly 12 seconds.
Sleep, debugger pauses or heavy load may also trigger it. A process marker
helps identify abrupt exits on the next logged launch. It cannot recover
a native stack after termination. A stuck interpreter, pre-Python setup
failure, disk error or power loss can prevent a final entry. A silent
wrong result may require a clear description or a level 3 reproduction.
