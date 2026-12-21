# Windows remote client — v0.021 development preview

Windows runs the SSH companion only. Native Windows qualification of this source candidate and the optional executable is pending. No executable is included.

## One-click source startup

1. Extract the ZIP to a normal user-owned directory.
2. Double-click **Launch-Windows.cmd**. No separate Prepare or Get script is required. If the local build environment is not ready, the launcher calls Prepare. Missing Python opens a native Windows Yes/No dialog (default No) for a per-user Python 3.13 install via winget, with the official download page as a manual fallback. If the newly installed interpreter is not discoverable immediately, reopen the launcher. Python installation is an optional system change; the application itself stays portable. PySide6 is downloaded into the folder-local venv only with a graphical Yes/No confirmation. Both dialogs use built-in Windows PowerShell and Windows Forms before Python/Qt is available. If the dialog fails, setup refuses rather than installing silently. The source console still shows progress and errors; the frozen EXE does not need these Python/Qt setup dialogs. A working environment is not reinstalled.
3. The Windows application checks OpenSSH before opening Qt. A working explicitly selected runtime is retained, and a recent identifiable system suite is accepted. Missing/broken OpenSSH or an unselected system version below 9.9 (conservative cutoff; not a precise compatibility claim) prompts for an optional portable runtime download. This reuses the exact official 10.4.0.0p1 Preview asset/hash from the previous launcher. The runtime is extracted to `%LOCALAPPDATA%\mervlan-tools\client\runtimes\portable-openssh-10.4` and selected through the existing client-local preference. No PATH, system OpenSSH or service changes; no arbitrary adjacent folder is trusted. A pre-existing managed folder requires explicit consent to reuse and an incomplete folder is never overwritten. Failed or declined setup does not replace the prior selection. The GUI still opens so a trusted alternate runtime can be selected.
4. Open an existing saved workspace and Connect. No reenrollment is needed for a working pin and authorized key. New connections still require independent fingerprint verification. The OpenSSH path in the editor is automatically preselected after setup.

`Get-Portable-OpenSSH.cmd` is retained as an explicit setup-only shortcut. It invokes the same consent-based startup helper (and prepares the Python/Qt environment if necessary); it does not open a workspace. The source launcher and future frozen EXE use the same Python OpenSSH startup module. The frozen EXE bundles Python/Qt and will not ask to install them. The maintainer accepted the earlier consent-based startup and a prior frozen build. Qualify the exact source and EXE you plan to use. Do not remove your working Python or SSH installation just to test this.

## Build and qualify

Use a normal, non-admin Windows 10/11 x64 account on a private NTFS filesystem. Extract the ZIP to any suitable directory. A complete Windows OpenSSH Client (`ssh.exe`, `ssh-keygen.exe`, `ssh-keyscan.exe`) is required. The launcher supports automatic portable runtime preparation and selection when the existing suite is missing or the system version is potentially affected. See the instructions above. Do not install OpenSSH Server on the Windows client. An existing 64-bit Python 3.10+ (3.12/3.13 recommended) with venv and pip is needed on the build/test computer only. Internet access to the Python package index is needed to retrieve PySide6 Essentials and PyInstaller. No MerVLAN Tools installation, registry registration or service is performed. The scripts use only a folder-local `.build-venv` and output folders.

From the extracted directory in Command Prompt (or double-click the relevant CMD):

1. `Prepare-Windows.cmd` — prepare isolated source/build environment.
2. `Test-Windows.cmd` — run native client and Qt fixtures, no network/routers. See the [acceptance checklist](DAILY-ACCEPTANCE.md) for manual checks. Report the actual native output.
3. `Launch-Windows.cmd` — run the shared GUI in remote-only mode, with a diagnostic console. Test source first.
4. `Build-Portable-Windows.cmd` — build the single-file, windowed, icon-bearing executable. It refuses to overwrite an existing output. The result should be `dist\MerVLAN-Tools-v0.021.exe`. The script retrieves PyInstaller into the same local build environment. Test the resulting EXE separately; a source pass does not prove a frozen build works.

The executable is unsigned and has no installer. It bundles Python/Qt, extracts its runtime into a temporary directory, and uses the selected portable or system Windows OpenSSH Client. It is not a dependency-free or zero-persistence program. Python/PySide6/PyInstaller are not required on an end-user machine once the executable is built. An external Windows OpenSSH runtime remains required; no SSH binaries are bundled in this release. Do not disable OS security controls to run it. Do not distribute an unqualified EXE.

## First connection

Use the matching v0.021 Ubuntu host to exercise all current capabilities. The Ubuntu GUI can remain closed. Older protocol-1 hosts offer their advertised subset. In the Windows saved-workspace chooser, Add connection. Enter the actual reachable Ubuntu IP/hostname, SSH port, user and **absolute Ubuntu toolkit directory**, not a Windows path. Generate a fresh client identity or select an existing one. Keep keys on the client in a private user-owned NTFS directory (default is the Windows user's `.ssh` directory). Never send the private key to Ubuntu or include it in support logs. Copy the complete setup command from the editor, paste it once into the trusted Ubuntu console under the target account, then compare and confirm the exact independently obtained host fingerprint in the wizard. Test connection and Connect. No manual fingerprint insertion into a second command is required. Existing pins are never silently replaced. OpenSSH key permissions must be accepted by native OpenSSH; Windows ACL behavior is not yet qualified. Don't loosen ACLs or disable verification.

Check workspace identity, archive list, sorting, copy path, Light verification against current source, optional reviewed unique-output archive creation, disconnect and reconnect, cancel, exit, and saved profile reuse after restarting. Check the actual EXE opens with its icon and no SSH console popups. Repeat the connection with the EXE; run from another directory if convenient. Verify local Ubuntu still sees the same created archive. Exercise the individually opted-in host operations listed in the [acceptance checklist](DAILY-ACCEPTANCE.md). Remote deletion and complete private folder backup remain unavailable.

For live replacement/restore or Router Actions, enable the corresponding
permissions in the saved connection and reconnect. Ubuntu host configuration
uses the separate **Request host configuration and onboarding permission**.
See [Deployment and Router Actions](DEPLOYMENT.md).

## Portability and state

The executable may be moved independently of application state. Saved server profiles, host pins and remote window preferences persist under `%LOCALAPPDATA%\mervlan-tools\client`. Client identities default under `%USERPROFILE%\.ssh`; a custom private location can be selected. These files are not embedded into the executable. Moving/deleting the executable does not revoke or delete SSH keys. Profile removal remains distinct from identity deletion and host authorization revocation. Managed key retirement is separate from profile removal. Authorization removal is manual. Windows ACL and hard-link support must be verified; use NTFS for the initial build and key/profile storage. The initial Windows build does not claim support for shared or removable filesystems, ARM64 or older versions of Windows.

## Headless host / boot

The Ubuntu OpenSSH server is the listening service. On authentication, the client launches `tools.sh remote-session` using the selected Ubuntu toolkit directory. The toolkit session is a foreground child of SSH and exits on session closure; it is **not a daemon**. An open Ubuntu desktop is unnecessary. For availability after reboot, the existing Ubuntu SSH service must be enabled/available and the toolkit directory, account and storage accessible; no MerVLAN Tools boot service is required. No boot registration is performed by this package. An optional Ubuntu desktop login entry is independent of headless service availability.

### v0.021 development preview

`Build-Portable-Windows.cmd` targets `dist\MerVLAN-Tools-v0.021.exe`.
The shared client runs router operations through the Ubuntu host. Native
Windows startup, ACL and frozen qualification for this candidate are deferred
to the final Windows stage. Existing saved Ubuntu trust and identity paths
remain reusable.

For v0.021 test plans update the Ubuntu toolkit and Windows client together.
See [Tests and recovery](ROUTER-TEST-PLAN.md). The optional Router Actions restart permission
is new. Before returning to an older client, clear it and save the connection
using v0.021, or keep a separate connection profile for v0.021.

For the v0.021 workflow use matching Ubuntu and Windows source folders.
Point the saved Ubuntu toolkit path at the extracted source directory and reconnect.
Git inspection runs on Ubuntu with private artifact permission. Read
[Deployment](DEPLOYMENT.md) before enabling follow-up operations.
