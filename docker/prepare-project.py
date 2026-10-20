#!/usr/bin/env python3
"""Prepare /project inside the environment image (run by docker/Dockerfile.env).

For a plain Lean+Mathlib environment, writes a Lake project that requires Mathlib at the
given revision, resolves it and downloads the prebuilt Mathlib (`lake exe cache get`).
For a library environment (CSLib, Physlib, ...), clones the repository at the revision,
downloads the Mathlib cache and builds the library's modules named in the default imports.
Finally writes a smoke-test file importing the default header. Standard library only.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lean-version", required=True)
    ap.add_argument("--mathlib-rev", default="")
    ap.add_argument("--repo-url", default="")
    ap.add_argument("--repo-rev", default="")
    ap.add_argument("--imports", default="import Mathlib")
    ap.add_argument("--subdir", default="", help="the Lake package's directory inside the repository (e.g. backends/lean for Aeneas)")
    ap.add_argument("--build-env", default="", help="extra environment for the build, space-separated K=V (e.g. CI=1)")
    ap.add_argument("--umbrella", default="", help="a library root module to (re)generate as the import of every module beneath it (for libraries whose root is empty, e.g. TauCeti)")
    a = ap.parse_args()
    root = Path.cwd()
    project = root / a.subdir if a.subdir else root
    toolchain = f"leanprover/lean4:v{a.lean_version}"
    imports = [line.strip() for line in a.imports.split("\n") if line.strip()]
    modules = [line.split(None, 1)[1] for line in imports if line.startswith("import ")]

    if a.repo_url:
        run(["git", "init", "-q", "."])
        run(["git", "remote", "add", "origin", a.repo_url])
        run(["git", "fetch", "-q", "--depth=1", "origin", a.repo_rev])
        run(["git", "checkout", "-q", "--detach", "FETCH_HEAD"])
        if not project.is_dir():
            sys.exit(f"no {a.subdir} in the repository")
        actual = (project / "lean-toolchain").read_text().strip()
        if actual != toolchain:
            sys.exit(f"repository toolchain {actual} does not match {toolchain}")
    else:
        if not a.mathlib_rev:
            sys.exit("either --mathlib-rev or --repo-url is required")
        (project / "lean-toolchain").write_text(toolchain + "\n")
        (project / "lakefile.toml").write_text(
            'name = "eureka_env"\ndefaultTargets = ["EurekaEnv"]\n\n'
            '[[lean_lib]]\nname = "EurekaEnv"\n\n'
            '[[require]]\nname = "mathlib"\n'
            'git = "https://github.com/leanprover-community/mathlib4.git"\n'
            f'rev = "{a.mathlib_rev}"\n')
        (project / "EurekaEnv.lean").write_text("")
        run(["lake", "update"])
        mathlib_toolchain = (project / ".lake/packages/mathlib/lean-toolchain").read_text().strip()
        if mathlib_toolchain != toolchain:
            sys.exit(f"Mathlib {a.mathlib_rev} uses {mathlib_toolchain}, not {toolchain}")

    # Prebuilt Mathlib (and dependencies). Older Mathlib uses `lake exe cache get`; recent Lake
    # also has `lake cache get` for packages that enable the artifact cache.
    env = {**os.environ, **dict(kv.split("=", 1) for kv in a.build_env.split() if "=" in kv)}
    os.chdir(project)
    if a.umbrella:
        # `import <umbrella>` then brings in the whole library, which is what a default header needs.
        root_dir = project / a.umbrella.replace(".", "/")
        mods = sorted(".".join(f.relative_to(project).with_suffix("").parts) for f in root_dir.rglob("*.lean"))
        text = "".join(f"import {m}\n" for m in mods)
        # Mathlib's style linters run on the library's own files (`weak.linter.*` in the
        # lakefile, often with `warningAsError`); the `longFile` one rejects a root this big.
        # It is Mathlib's option, so set it only when Mathlib is a dependency.
        manifest = project / "lake-manifest.json"
        if manifest.exists() and '"name": "mathlib"' in manifest.read_text():
            text += "\nset_option linter.style.longFile 0\n"
        (project / (a.umbrella.replace(".", "/") + ".lean")).write_text(text)
        print(f"umbrella {a.umbrella}: {len(mods)} modules", flush=True)
        # Recent Lean rejects a module that imports the same module twice; large generated
        # libraries occasionally contain one. Dropping the repeat changes nothing else.
        fixed = 0
        for f in root_dir.rglob("*.lean"):
            lines = f.read_text().splitlines(keepends=True)
            seen, out, changed = set(), [], False
            for line in lines:
                key = line.strip()
                if key.startswith("import ") and key in seen:
                    changed = True
                    continue
                if key.startswith("import "):
                    seen.add(key)
                out.append(line)
            if changed:
                f.write_text("".join(out)); fixed += 1
        if fixed:
            print(f"umbrella {a.umbrella}: removed duplicate imports in {fixed} file(s)", flush=True)
    try:
        run(["lake", "exe", "cache", "get"], env=env)
    except subprocess.CalledProcessError:
        print("lake exe cache get failed; trying lake cache get", flush=True)
        run(["lake", "cache", "get"], env=env)
    if a.repo_url:
        # Build the library's own modules (Mathlib comes from the cache).
        targets = [m for m in modules if m != "Mathlib"]
        if targets:
            # LAKE_JOBS (from build_env) caps parallelism so a big library build does not starve
            # the gateway's workers on the same machine.
            jobs = ["-j", env["LAKE_JOBS"]] if env.get("LAKE_JOBS") else []
            run(["lake", "build", *jobs, *targets], env=env)
    # Make sure every default import loads.
    smoke = project / ".engine-smoke.lean"
    smoke.write_text("\n".join(imports) + "\n#eval 1 + 1\n")
    run(["lake", "env", "lean", str(smoke)], env=env)
    # Record the module search path and default header for the worker, which never runs Lake
    # (at the image root, where the entrypoint looks).
    lean_path = subprocess.run(["lake", "env", "printenv", "LEAN_PATH"], check=True, capture_output=True, text=True, env=env).stdout.strip()
    (root / ".engine-lean-path").write_text(lean_path + "\n")
    (root / ".engine-imports").write_text("\n".join(imports) + "\n")
    # Drop Lake's own cache binary and the git history to keep the image small. Lake is not
    # used after this point (it would want the git metadata back).
    for path in project.glob(".lake/packages/mathlib/.lake/build/bin/cache*"):
        path.unlink()
    for git_dir in list(project.glob(".lake/packages/*/.git")) + [root / ".git"]:
        if git_dir.is_dir():
            subprocess.run(["rm", "-rf", str(git_dir)], check=False)


if __name__ == "__main__":
    main()
