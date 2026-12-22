# MerVLAN Tools

> [!WARNING]
> **Development only · v0.024. Regular users should not install or run this toolkit.**
> For normal installation and everyday use, follow the [MerVLAN documentation](https://github.com/r80xcore/mervlan#readme).

I use this toolkit to develop, test and maintain MerVLAN. It is intended only
for developers and maintainers working on MerVLAN or a development fork.
It assumes experience with Linux, SSH, router administration and recovery.
I do not provide end-user support, troubleshooting or compatibility guarantees.

**Live operations can replace router files, interrupt wireless service, reboot
devices and disconnect your management session.** Use isolated development
hardware and have a working recovery path.

## What I use it for

- Inspect a checkout, compare Git revisions and review differences against live router files.
- Review replacements, back up originals, deploy selected files and verify restores.
- Run selected tests or configure the full suite, including worker count and recovery steps.
- Follow router logs, compare evidence with device baselines and investigate interrupted operations.

Ubuntu hosts the checkout, operations, router trust and evidence. The Windows
desktop connects to that Ubuntu host over SSH. Ubuntu also supports a native
desktop and CLI. The router does not need this toolkit installed.

## Start in a development environment

Use matching v0.024 source trees on both computers. Keep the toolkit separate
from the MerVLAN checkout. Start with read-only permissions.

### Ubuntu

From the toolkit directory, check the version using Python 3.10 or later.
A headless operational host does not need Qt.

```sh
sh tools.sh --version
```

For the native desktop, review the setup script before installing dependencies.

```sh
sh setup-ubuntu.sh --gui
sh launch-gui.sh --local
```

### Windows companion

Review [Windows setup](docs/WINDOWS-PORTABLE.md), then run **Launch-Windows.cmd**
from the extracted toolkit. Follow [SSH setup](docs/CLIENT-SETUP.md) to verify
the Ubuntu host. Set the remote toolkit path to the folder containing
`tools.sh`. On the dashboard choose **Folders…** and add the Ubuntu parent
directory containing your MerVLAN checkouts. Existing saved roots are reused.

## Before working on a device

Read the [first-use checklist](docs/DAILY-ACCEPTANCE.md) and
[security notes](SECURITY.md). Confirm the checkout, target and backup before
any live change. This candidate has Linux fixture coverage. Native Windows
and live hardware qualification are pending.

| Task | Guide |
| --- | --- |
| Configure access | [Router onboarding](docs/ROUTER-ONBOARDING.md) |
| Replace, verify and recover files | [Deployment](docs/DEPLOYMENT.md) |
| Run controlled tests | [Test plans](docs/ROUTER-TEST-PLAN.md) |
| Inspect failures | [Router diagnostics](docs/ROUTER-DIAGNOSTICS.md) · [Application logs](docs/LOGGING.md) |
| Work from a terminal | [CLI](docs/CLI-REFERENCE.md) |
| Adapt the toolkit | [Backend](docs/BACKEND-CONTRACT.md) · [Protocol](docs/REMOTE-PROTOCOL.md) |

## Forking and development

You are welcome to use this as a starting point for your own development.
Use synthetic fixtures and review MerVLAN-specific paths, targets and upstream
URLs before adapting it. See [Contributing](CONTRIBUTING.md) for the offline
test commands and [Changes](CHANGELOG.md) for this version.

Licensed under the [GNU General Public License, version 3](LICENSE).
