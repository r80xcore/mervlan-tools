# Development and forks

This is a maintainer workspace. Forks are welcome under the [license](LICENSE).
Changes should preserve the shared Python backend, narrow SSH protocol and
explicit confirmation of live actions. Keep router-specific access out of
the UI. No maintainer review or support is promised.

Use an isolated Ubuntu test account with Git, OpenSSH client, Python 3.10+
and the dependencies in requirements-gui.txt. From the repository root run
these tests with the Python environment that has Qt installed.

```sh
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -v
```

Windows qualification uses Test-Windows.cmd. Use disposable fixtures.
Do not use live SSH credentials, private checkouts or router captures in CI.
Use a separate reviewed hardware plan for tests that could disrupt a device.

Before sharing a fork, review the files selected for commit and run
`detect-secrets scan --all-files --no-verify` in a clean source tree.
Investigate every result privately. The ignore file cannot protect files
already tracked by Git. Never publish from a directory holding real evidence.
