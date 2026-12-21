# Light size and scan boundary — 2026-11-04

The previous recursive extension admissions selected 10,248 files and produced
68,148,594 bytes. Most space came from experiment inventory/preservation JSON,
artifact catalogs, and copied fixture code. Removing individual symlink paths
had not fixed this selection boundary.

Light now admits experiment Markdown reports and named source-identity manifests
in area/revision/review folders (at most three directory levels below
`dev-tools/experiments/`). It denies experimental scripts, arbitrary JSON,
artifact catalogs, and deeper execution trees by default. These remain available
in Full diagnostic. Runtime code, maintained tests/fixtures, tools/docs and the
approved SSH profile retain their existing admissions. The archive writer,
verification/atomic publication logic, Full mode, backup mode and shell menu
were not modified in this round.

Measured default CLI run: 398 source files, 3,194,172 bytes (about 3.05 MiB),
5.89 seconds, exit 0; independent verification PASS. This is about 95.3% smaller.
Metadata comparison with the preceding large ZIP confirmed all 262 non-experiment
files and all 90 experiment Markdown reports were retained. Experiment context
is now 136 files / 400,124 compressed bytes. Measurements describe that snapshot,
before this validation note was added; the final archive is regenerated afterward.

Validation:

- `python3 -B tools/compress_for_audit/tests/audit_archive_test.py`: 24 PASS.
  The new case verifies exclusion of large snapshot/artifact names and experimental
  scripts, retention of report/source-identity context at the boundary, and pruning
  50 arbitrarily named case directories before source traversal. It confirms Full
  still includes the excluded experiment material. Unicode and source-ancestor
  replacement checks continue under canonical maintained test fixtures.
- `sh tools/tools.sh compress-for-audit --light`: PASS on the actual checkout.
- `python3 -B tools/compress_for_audit/verify_light.py --root "$PWD" mervlan-audit.zip`:
  independent membership, bytes, manifest, policy and required source checks PASS.
- Archive Python syntax compiled in memory; PASS. `git diff --check` and changed
  untracked files compared to saved originals with `git diff --no-index --check`:
  PASS. No shell file changed.
- Local gate: `sh dev-tools/tests/local/run_all.sh` exited 1 with
  `LOCAL_TEST_SUMMARY shell=82 node=3 failures=1`. `dispatcher_context_export_contract_test.sh` failed
  silently in the gate. Its dispatcher and test source match the previous validated
  snapshot. A traced isolated rerun passed but left its PID-named scratch folder;
  a subsequent plain rerun failed on reused fixture state. The same contract with
  only its scratch path made unique passed. No dispatcher/test source was edited;
  this existing fixture-isolation issue is not counted as a clean gate pass.
  Two optional saved-live MAIN/NODE1 fixtures were unavailable and skipped.

The repository's `mervlan-audit.zip` is regenerated with the focused selection.
No backups, device state, credentials, or unrelated source files were changed.
No device contact, deployment, commit, or push. Logs:
`/tmp/mervlan-light-size-*.log` and `/tmp/mervlan-tools-light-size-gate.log`.

---

# Light fixture-selection follow-up — 2026-11-04

The reported failure was menu option 2 (Light), not Complete backup. The earlier
`runs/` exclusion did not cover P1 independent QC `focused-matrix-cases/` or
S16 regression outputs. A metadata-only audit found 106 selected fixture links
in the expanded checkout; no link targets were opened.

Light now prunes experiment `source/` clones, runtime `safety/` state,
`focused-matrix-cases/`, and `provider-edge-cases*`, in addition to `runs/`.
The Git selection policy and independent writer guard use the same boundary.
The source/safety rules cover arbitrary enclosing output directory names.
Harnesses/reports/manifests outside those trees stay admitted. Canonical
production symlinks still fail closed. Full diagnostic and Complete backup
selection and symlink behavior were not changed. New harnesses should put their
generated execution trees under `runs/` or `raw/`.

Validation:

- `python3 -B tools/compress_for_audit/tests/audit_archive_test.py`: 23 PASS.
  The new regression covers the exact P1 QC shape, provider reruns, an arbitrary
  future source-clone location, an aliased source directory, and S7 bootstrap
  state; it checks pruning before traversal, retained reports, independent Git
  verification and Full-mode link preservation.
- Real CLI: `sh tools/tools.sh compress-for-audit --light --output /tmp/mervlan-tools-20261104-light.zip --no-force`: exit 0,
  10,248 files, 68,147,778 compressed bytes, completeness PASS.
- `python3 -B tools/compress_for_audit/verify_light.py --root "$PWD" /tmp/mervlan-tools-20261104-light.zip`: exit 0,
  independent completeness PASS for all 10,248 files. This verifies the snapshot
  before the documentation follow-up was written.
- Archive Python files compiled in memory; PASS. `git diff --check` and changed
  untracked archive files checked against their saved originals with
  `git diff --no-index --check`; PASS.
- Local gate: `sh dev-tools/tests/local/run_all.sh` exited 0 with
  `LOCAL_TEST_SUMMARY shell=82 node=3 failures=0`. Two optional MAIN/NODE1
  saved-live fixtures were absent and skipped by the existing test.

No shell files or device runtime files changed in this follow-up. No device
contact, deployment, commit, or push. Existing evidence, connection profiles,
archives, and unrelated development work were preserved. Logs are under
`/tmp/mervlan-tools-20261104-*.log`.

---

# Archive modes validation — 2026-11-03

Linux host; local tooling only. No device contact, deployment, commit or push.
Unrelated source changes, local profiles, collection-agent files, and the
historical compressor were preserved. The approved connection-profile/backup
exceptions are documented in the developer rules and local root guide.

## Current checks

- `python3 -B tools/compress_for_audit/tests/audit_archive_test.py`: 22 tests PASS.
  Includes CLI/menu dispatch, copied-tool roots, mode conflicts, profile inclusion,
  pruning the exact reported generated-run symlink, regular/dangling/external/
  looping links, complete backup restore, modes/empty directories, private-file
  exclusions, source changes, bad payload detection, failed publication, output
  self-exclusion, existing-output protection, and Light independent verification.
- Both changed shell files (`tools.sh`, `compress-for-audit.sh`): host `/bin/sh -n`,
  `busybox sh -n`, and ShellCheck PASS.
- All tool Python files compiled in memory; PASS.
- `git diff --check` and changed untracked tool files checked against their
  original copies using `git diff --no-index --check`; PASS.
- `sh dev-tools/tests/local/run_all.sh`: PASS, shell=82, node=3, failures=0
  (exit 0). Two optional MAIN/NODE1 saved-live correlation fixtures were absent
  and skipped by the existing test; those cases were not exercised.

## Actual checkout CLI runs

```sh
sh tools/tools.sh compress-for-audit --light --output /tmp/mervlan-tools-actual-light.zip
sh tools/tools.sh compress-for-audit --full --output /tmp/mervlan-tools-actual-full.zip --no-force
sh tools/tools.sh backup --output /tmp/mervlan-tools-actual-backup.tar.gz
```

All three exited 0 after exact membership, SHA256/payload, link and source-inventory
checks. The first Light run selected 404 files and reproduced successful handling
of the originally failing path. Full selected 149,355 files, 45,477 directories
and 101 symlinks (360,515,021 compressed bytes). Complete backup selected 184,643
files, 46,162 directories and 101 symlinks (1,500,234,421 compressed bytes).
Counts describe those snapshots, before this validation note was updated.
All outputs are private files under `/tmp`; repository output archives were not
replaced by these checks. Complete backup was not extracted over the checkout.

A separate ZIP-reader spot check confirmed Full includes the connection profile
and the exact reported symlink, contains 101 Unix symlink entries, and excludes
Git metadata. The system `tar -tzf` independently accepted the complete backup
and located both the profile and `.git/HEAD` without printing their contents.
Synthetic restore checks verified file bytes, executable/private permissions,
empty directories and link metadata. External link targets were never opened.

Final Light independent verification: PASS using
`python3 -B tools/compress_for_audit/verify_light.py --root "$PWD" /tmp/mervlan-tools-actual-light.zip`.
The finished checkout is repackaged after this note is written, and its exact
Git-selected membership, source bytes, manifest hashes and policy are checked.

The human interactive menu check is left to the user. Collection-agent argument
passing was checked with a synthetic Bash stub; no real collection/reboot action
was invoked. No router validation applies to these host-only archive changes.
Logs are retained under `/tmp/mervlan-tools-*.log`.

---

# Historical Light-only validation (before Full diagnostic and Complete backup)

The following original record describes the earlier implementation and its
source identities; it is not the current archive-mode validation.

# Light audit validation

Host: Linux; local tooling only. No router contact, deployment, commit, or push.
All new static files, documentation, policy, and tests reside under `tools/`.

## Source identities

- HEAD: `28163d93355876211a14cd2122470e59e4bbf520`.
- Pre-existing tracked dirty-diff SHA256: `b28dbf5319a6ce7266a02ce35afb4600141e5acbb3a6c79a1df9cdb5f9fa25e3`; preserved.
- S12-P1 `final-source.sha256`: all 14 entries verified unchanged.
- Current repository `.gitignore` and historical backup compressor: unchanged.

```text
f9dce347dc856f601836dd61bbafc5661431cba6652897ad4b104f70af082bba  tools/tools.sh
d78b8ae3b735df00df9d2be51b40d9817087d7cebc9789935c7626dcf9adc788  tools/compress_for_audit/compress-for-audit.sh
ba9ce7cc4f9a8ebc55248d48ea2d26b5cbfb9846b7924f9847f4b3a06b44ae36  tools/compress_for_audit/audit_zip.py
d2d32d3d7dff56c37727fd0634d85a8e310968756c12aa48b3a68eb3b4510dd5  tools/compress_for_audit/light.gitignore
4d6e9eb2810bdc5b4fd4ddd0a59281a9ab444e5aa819c73fd8b94fbb437019a1  tools/compress_for_audit/verify_light.py
fc1657cd659ef7cf3dcca939cad02edd547e11606c49325abe80acf58f76a671  tools/compress_for_audit/tests/audit_archive_test.py
691c78a57f8f3965e90444320a5eb7043bd26190c5c0ccf1958b0a0e97932cdb  tools/compress_for_audit/README.md
```

## Checks

- Focused synthetic tests: 16 passed.
- Both changed shell files: `/bin/sh -n`, `busybox sh -n`, and ShellCheck passed.
- All three tool Python files: compiled in memory successfully.
- `git diff --check`: passed; added tools also checked for whitespace errors.
- `sh dev-tools/tests/local/run_all.sh`: PASS, shell=82, node=3, failures=0 (exit 0).
- Two optional saved-live correlation fixtures (MAIN/NODE1) were unavailable
  and skipped by their existing test; those saved-device cases were not exercised.

## Archive verification

The independent verifier uses a temporary empty Git index, not the writer's
directory walker, and compares exact inventory, duplicates, path safety,
source bytes, manifest hashes, policy identity, and required entrypoints.
Current S5–S12 libraries and S12-P1 source/tests/reports/manifests are included.
Frozen trees, generated evidence, archives, and sensitive files are excluded.
The tracked credential example template is deliberately excluded conservatively.

No device tests apply to this host-only tooling change. Full-mode behavior
and the historical backup compressor remain unqualified and unchanged.
Raw test output is retained locally in `/tmp/mervlan-light-focused.log` and
`/tmp/mervlan-light-local-gate.log`; it is not packaged.
