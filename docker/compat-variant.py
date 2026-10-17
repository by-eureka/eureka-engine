#!/usr/bin/env python3
"""Print the compat variant (a directory under lean/compat/) for a Lean version string.

    python3 docker/compat-variant.py 4.33.0   -> current

`current` is the variant the sources in lean/EurekaEngine/ use (Lean 4.28 and later);
`pre-raw` is for toolchains before `String.Pos.Raw` existed (Lean 4.21 … 4.25).
"""
import re
import sys

version = sys.argv[1]
m = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
if not m:
    sys.exit(f"bad version {version}")
major, minor, _ = (int(x) for x in m.groups())
print("pre-raw" if (major, minor) < (4, 26) else "current")
