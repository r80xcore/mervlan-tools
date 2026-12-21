# Router identity onboarding — v0.005-A2

## Current remote workflow (A2)

1. Install/extract the A2 package on Ubuntu and on the remote client. In the saved connection editor, set the toolkit directory to the Ubuntu A2 folder. Check **Request permission to edit host settings and create router keys**, then save and connect. No new host SSH enrollment or fingerprint is needed for an unchanged endpoint.
2. Open **Configuration & Environment**. Existing saved settings are editable and are saved on Ubuntu after explicit confirmation. Remote paths are absolute Ubuntu paths; client file browsing is deliberately disabled. Existing profile files can be selected by path, but direct remote profile file editing/template creation is not supported yet.
3. Press **Generate host router key…**. Approve. A fresh key is created in the Ubuntu config directory under `router-identities/`, normally `~/.config/mervlan-tools/router-identities/`. The guide opens with public key/fingerprint and status. Copy public key for manual ASUS enrollment if desired. Generation alone does not change the active key. You may safely test without enrolling anything.
4. The new key path is filled in the SSH key override field. Press **Save configuration** to activate it, ideally after enrollment. No existing key is deleted or overwritten. Clear the override to return to the profile identity, or enter your previous absolute Ubuntu path. **Choose generated host key…** recalls keys already generated on Ubuntu.
5. The guide now reports completion even after it closes: verified public/private correspondence, unverified, or failure. This does not verify connectivity to ASUS.

Configuration is shared by native and remote clients. If another workspace saved changes, reconnect before using a stale session. If generation or saving loses its result, reconnect, inspect the saved settings and generated key list, and do not blindly repeat. The new permission is separate from audit creation; keep disabled to connect read-only or to an older server. Older clients may reject a newly enabled client profile field; disable the permission in A2 before rolling back.

The remaining A1 sections are historical and describe the unchanged guide and native workflow.

# Router identity onboarding — v0.005-A1

## Scope

The accepted D2-R2 baseline supports Ubuntu native, Ubuntu remote and Windows remote. The maintainer reported all Windows tests passing (two skips), successful startup and successful portable EXE build. A1 adds the first small router-onboarding increment. It does not enable any router transport, automatic enrollment, trust scan, authenticated probe, remote identity creation, deletion, or configuration editing. Existing local identity creation is retained.

## Native Ubuntu

Open Configuration & Environment > ASUS router SSH identity. To use the existing configured identity, press **ASUS enrollment / removal guide…**. To select a different identity, use the SSH key override chooser; to create an identity use **Create local key…**, explicitly approve the unencrypted ED25519 pair, and choose a new path in an owned 0700 directory. Save configuration only if you intend to change the active identity. The guide can inspect the chosen unsaved identity locally without changing configuration. Do not select or save a disposable test identity as your working router key.

The guide displays a canonical public key (comments stripped), SHA256 fingerprint, exact selected identity path, correspondence status and manual ASUS enrollment/removal instructions. The Copy public key button is enabled when local correspondence is verified. For a missing public sidecar, derive the public key with local ssh-keygen without writing any files. An existing public sidecar must match the derived public key if derivation succeeds. Encrypted keys are not prompted for; an existing public key can be displayed but correspondence is explicitly unverified. A mismatched public key refuses the guide. Private key bytes are never read by Python, displayed, or transferred; the local ssh-keygen utility derives public data from the private identity. No password prompts.

CLI (native):

```
sh tools.sh key guide
sh tools.sh key guide --key-path /path/to/disposable-key
```

Interactive CLI option 11 offers the same guide.

## Ubuntu and Windows remote

Run A1 on the operational host and use the accepted SSH connection profile with its toolkit directory updated to the A1 folder. Use A1 on the client as well. In Configuration & Environment, the ASUS enrollment/removal guide requests only the server-configured identity. The GUI cannot select an arbitrary server path or generate or delete a remote identity in this increment. Older protocol-1 servers remain compatible, but disable this new button. No new Python dependencies, no new settings fields and no changes to the client-to-host identity workflow.

Remote CLI (from Ubuntu):

```
sh tools.sh remote router-key-guide loopback
```

The public key and its fingerprint are returned, never private bytes. The authenticated server account remains the trust boundary. The read-only capability is not router connectivity or proof of enrollment. No command is executed on a router.

## ASUS guidance sources

- ASUS official RT-AX95Q demonstration interface, Administration > System, includes Authorized Keys: https://demoui.asus.com/Advanced_System_Content.asp
- ASUS support guidance on enabling SSH under Administration > System and selecting LAN only: https://www.asus.com/support/faq/1048201/
- Historical Asuswrt-Merlin SSHD wiki discusses public-key authentication: https://github.com/RMerl/asuswrt-merlin/wiki/SSHD/05893c9d84766ca89cca67664595cee9636fa3b8

Exact menu labels and supported key types vary by firmware. Do not assume AiMesh propagates an authorized key to every node; verify later in the authorized native connectivity milestone. The user manually controls enrollment and removal in ASUS WebUI. No automated router settings mutation, WAN SSH enablement, terminal enrollment command, or deletion of other keys.

## Next increment

A2 will separately review managed server-side identity creation from authenticated remote GUI, explicit selection and retirement, with host authorization, no arbitrary path writes, no automatic retry after uncertain results, and no existing-key overwrite. Host key deletion/revocation is distinct from router identity deletion/revocation. B will qualify router trust and connection testing. Do not enable the retained legacy collection/reboot scripts before the required transport and qualification contracts are satisfied.

## v0.006 candidate

Use [Router onboarding and diagnostics](ROUTER-DIAGNOSTICS.md) for connected
workflows, strict endpoint pinning, collection and managed retirement. The
instructions above record the A2 identity-only workflow.
