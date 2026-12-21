# Service Link

![Service Link](service-link.svg)

The editable source is [service-link.svg](service-link.svg). The M, port and
wrench were drawn for MerVLAN Tools from SVG shapes and paths. No fonts,
third-party graphics or earlier icons were used. Distributed under the
project's [GPLv3 license](../../LICENSE).

From the repository root, use a Python environment with PySide6 Essentials:

```sh
python3 mervlan_tools/assets/build_icon.py
```

Commit the SVG and both generated files together. The Windows build uses
the ICO for the executable and includes it as Qt application data. It has
16, 20, 24, 32, 40, 48, 64, 96, 128 and 256 pixel frames. Ubuntu windows
and newly created desktop entries use the transparent 512 pixel PNG.
Existing shortcuts keep their original launcher and icon until recreated.
