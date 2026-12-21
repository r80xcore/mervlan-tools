# Router onboarding and diagnostics

## Set up the Ubuntu operational host

1. In **Settings**, select an existing data-only profile or create a toolkit-private template. The recommended template is `mervlan_ssh_credentials.md` beside `config.json`. Save the configuration to select it, then edit the profile. A companion can create or edit that exact private file when its saved connection requests host configuration and onboarding permission. Native Ubuntu also offers its existing local file selectors.
2. Select an existing router identity or generate a managed identity on Ubuntu. Generation preserves the currently active identity. Review the public key and use the manual ASUS enrollment guide before selecting the new identity. Save the selection explicitly. Local correspondence and authenticated router access have separate results.
3. In **Diagnostics**, load the configured devices. If the operational Ubuntu account already has an independently verified entry for the exact endpoint in `~/.ssh/known_hosts`, use **Use saved Ubuntu host key…** to review and reuse it. Otherwise discover the intended device and copy the trusted-console fingerprint command from the review dialog. Confirm the exact fingerprint against trusted evidence. The pin binds the role, host and port. Discovery alone confers no trust.
4. Test the pinned connection. A test reports authenticated, untrusted, changed key, authentication failure, unreachable, timeout, algorithm unavailable or unknown. Each result applies to one device. The host checks strict OpenSSH verification with its configured account and key. Legacy SCP runs only for allowlisted individual reads when the device advertises SCP. The shell reports missing capability or transfer errors without changing firmware or lowering SSH trust. A changed pin requires separate independent review before any trust maintenance.

The managed retirement controls review the exact two paths, fingerprint and file identities. They refuse referenced, external, linked and stale identities. Reviewed unused pairs move into private retirement storage for recovery. For ASUS, follow the matching public line in Authorized Keys on each affected device. For the client-to-Ubuntu identity, use **Review Ubuntu revocation command** in the connection editor. The generated manual command requires a trusted Ubuntu console as the intended login user, preserves other authorized lines, makes a unique backup and asks the operator to verify alternate access. The toolkit does not execute that command.

The configuration and review checks assume cooperating writers under the same account. Retirement checks the saved override and known effective, repository, private and selected profiles. Client retirement checks saved workspaces. Keep separate records for identities used by other software or out-of-band profiles.

## Collect and review evidence

Select MAIN, a configured node, or all configured devices explicitly. Every selected device needs its own trusted pin. Baseline creates a fresh capture. Named evidence accepts a 1–64 character name composed of letters, digits, dot, underscore or hyphen, starting with a letter or digit. Paths are created below `router-evidence` in the configured private data directory, outside the two source trees.

Each capture has a summary, per-role captures and the original diagnostic categories. Fixed raw files are copied using the probed legacy SCP capability or streamed over pinned SSH. Fixed evidence trees are stored as tar streams without automatic extraction. Unavailable capabilities and interrupted transfers produce partial results. A missing marker records an absent path observed through the authenticated transport. A host timeout, endpoint refusal or lost connection cannot establish absence. Read the manifests and SHA-256 lists before sharing any artifacts. They record captured bytes and can include private network and settings evidence.

Use **List evidence** to select a capture and open its directory on native Ubuntu. A companion can review the result and copy the Ubuntu path. Companions can download reviewed evidence with scoped artifact permission. If a companion loses the terminal response, reconnect and review the inventory before another capture.

The reboot qualification dry run lists the 11 retained cases, individual or paired targets, stagger delays and the 600-second natural settlement. The native runner stays disabled pending a separately authorized and qualified live contract. The collection operation performs read-only device checks and does not invoke that runner.

## Noninteractive Ubuntu commands

```sh
sh tools.sh router targets
sh tools.sh router discover MAIN
sh tools.sh router probe MAIN
sh tools.sh router collect --target MAIN --mode baseline --ack-private
sh tools.sh router collect --target all --mode evidence --name after-observation --ack-private
sh tools.sh router evidence
sh tools.sh router reboot-plan RUN07
```

For pinning, pass the exact discovered host and port plus the independently verified fingerprint to `router pin ROLE --host HOST --port PORT --verified-fingerprint FINGERPRINT`. Repeat for each intended device. Companion equivalents use `sh tools.sh remote router CONNECTION ...`; review `remote router CONNECTION --help` for private profile, host configuration and managed identity operations. Use `remote key revoke-command CONNECTION --plain` to print the manual Ubuntu command. Captures return exit 0 for complete, 2 for partial and 1 for failed. A refused operation returns 3. A lost companion mutation result returns 4.

To reuse one saved Ubuntu key from the CLI, look for its fingerprint under
`known_hosts` in `router targets`, then use
`router pin-known-host ROLE --host HOST --port PORT --reviewed-fingerprint FINGERPRINT`.
This reads the exact saved entry again at confirmation. It refuses a disappeared
entry or an existing toolkit pin. The companion uses the Ubuntu account's
known-hosts file under the host configuration permission.

## Reviewing findings in v0.022

The **Baseline** capture type collects a fresh snapshot. To use one as a
reference, review the correct device and select **Mark known good**. Clear
baseline removes the local reference without deleting evidence. Open
**Compare baseline** or **Compare…** to review differences with a saved
capture. Automatic analysis writes findings.json when successful. The
viewer can reanalyse older files locally. A missing boot ID or bridge
observation limits comparison. See [Tests and recovery](ROUTER-TEST-PLAN.md)
for combined packages, guard limits and standalone device actions.
