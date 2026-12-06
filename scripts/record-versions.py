#!/usr/bin/env python3
"""Record what each resident environment image actually contains: the Lean toolchain and the
Mathlib revision (from the project's Lake manifest inside the image), into environments.json
(`lean_version`, `mathlib: {rev, input_rev}`, `dependencies`, and for umbrella libraries the
`excluded_modules` that clash with Mathlib), so the API and the website can show them.

    scripts/record-versions.py            # every environment whose image is present
    scripts/record-versions.py physlib    # just these
"""
import json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "environments.json"

def image_present(image):
    return subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0

def read_in_image(image, script, *args):
    r = subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c", script, "sh", *args],
                       capture_output=True, text=True, timeout=120)
    return r.stdout if r.returncode == 0 else ""

def main():
    data = json.loads(CATALOG.read_text())
    wanted = set(sys.argv[1:])
    changed = 0
    for env in data["environments"]:
        if wanted and env["name"] not in wanted:
            continue
        if not image_present(env["image"]):
            continue
        project = str(Path("/project") / (env.get("subdir") or ""))
        out = read_in_image(env["image"], """
            set -e
            cat "$1/lake-manifest.json"
            echo "@@"
            cat "$1/lean-toolchain"
            echo "@@"
            if test -f /project/.engine-umbrella-excluded; then
                cat /project/.engine-umbrella-excluded
            fi
        """, project)
        if out.count("@@") != 2:
            print(f"{env['name']}: could not read the manifest", file=sys.stderr); continue
        manifest, toolchain, excluded = out.split("@@", 2)
        try:
            packages = json.loads(manifest)["packages"]
            mathlib = next((p for p in packages if p.get("name") == "mathlib"), None)
            metadata = {
                "lean_version": toolchain.strip().split(":v", 1)[-1],
                "mathlib": {"rev": mathlib["rev"], "input_rev": mathlib.get("inputRev") or ""} if mathlib else None,
                "dependencies": [{"name": p["name"], "rev": p.get("rev", "")[:12],
                                  "input_rev": p.get("inputRev") or ""} for p in packages],
                "excluded_modules": json.loads(excluded) if excluded.strip() else None,
            }
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"{env['name']}: bad image metadata ({error})", file=sys.stderr)
            continue
        env.update(metadata)
        changed += 1
        ml = f"Mathlib {env['mathlib']['input_rev'] or env['mathlib']['rev'][:10]}" if mathlib else "no Mathlib"
        print(f"{env['name']:<16} Lean {env['lean_version']:<8} {ml}")
    if changed:
        CATALOG.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"{changed} environment(s) recorded")

if __name__ == "__main__":
    main()
