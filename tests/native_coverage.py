"""Measure the selected Lean worker's generated C using only the native unit suite."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

LEAN = Path(__file__).resolve().parents[1] / "lean"
IR = LEAN / ".lake/build/ir"


def tool(variable, name):
    if override := os.environ.get(variable):
        return override
    if executable := shutil.which(name):
        return executable
    if sys.platform == "darwin":
        return subprocess.check_output(["xcrun", "--find", name], text=True).strip()
    raise SystemExit(f"Install {name} or set {variable} to its executable")


def measure(destination, lcov=None):
    clang = tool("CC", "clang")
    profdata = tool("LLVM_PROFDATA", "llvm-profdata")
    cov = tool("LLVM_COV", "llvm-cov")
    prefix = Path(subprocess.check_output(["lean", "--print-prefix"], cwd=LEAN, text=True).strip())
    libs = prefix / "lib/lean"
    # Enumerate from the source tree so missing or untested modules cannot disappear.
    sources = sorted([*LEAN.glob("*.lean"), *(LEAN / "EurekaEngine").rglob("*.lean")])
    tests = sorted((LEAN / "Tests").rglob("*.lean"))
    profile_flag = "-fprofile-instr-generate"
    with tempfile.TemporaryDirectory(prefix="eureka-native-coverage-") as tmp:
        build = Path(tmp)
        objects = []
        for source in sources + tests:
            relative = source.relative_to(LEAN)
            generated = IR / relative.with_suffix(".c")
            if not generated.is_file():
                raise SystemExit(f"Missing {generated}. Run lake build and lake test in lean/ first.")
            obj = build / relative.with_suffix(".o")
            obj.parent.mkdir(parents=True, exist_ok=True)
            flags = [profile_flag, "-fcoverage-mapping"] if source in sources else []
            subprocess.run([clang, "-O0", "-I", prefix / "include", *flags, "-c", generated, "-o", obj], check=True)
            # Main and the test driver each define a process entry point. Pass the
            # unexecuted worker entry object's coverage map to llvm-cov separately.
            if relative != Path("Main.lean"):
                objects.append(obj)
        suffix = ".dylib" if sys.platform == "darwin" else ".so"
        runtime = sorted(libs.glob("libleanshared*" + suffix))
        binary = build / "unit-tests"
        subprocess.run([clang, profile_flag, *objects, "-o", binary, f"-Wl,-rpath,{libs}",
                        *runtime, libs / ("libInit_shared" + suffix), "-lm"], check=True)
        raw = build / "unit-%p.profraw"
        subprocess.run([binary], env={**os.environ, "LEAN_SYSROOT": str(prefix), "LLVM_PROFILE_FILE": str(raw)}, check=True)
        profile = build / "unit.profdata"
        subprocess.run([profdata, "merge", "-sparse", *sorted(build.glob("unit-*.profraw")), "-o", profile], check=True)
        generated = [IR / src.relative_to(LEAN).with_suffix(".c") for src in sources]
        inputs = [binary, "-object", build / "Main.o", "-instr-profile", profile, *generated]
        data = json.loads(subprocess.check_output([cov, "export", "--summary-only", *inputs]))
        if lcov is not None:
            with lcov.open("wb") as stream:
                subprocess.run([cov, "export", "--format=lcov", *inputs], stdout=stream, check=True)
    report = data["data"][0]
    measured = {Path(f["filename"]) for f in report["files"]}
    if measured != set(generated):
        raise SystemExit(f"Unexpected native coverage inventory: {measured.symmetric_difference(generated)}")
    for row in report["files"]:
        row["filename"] = str(Path(row["filename"]).relative_to(LEAN))
        summary = row["summary"]
        print(f"{row['filename']}: {summary['functions']['percent']:.2f}% functions, "
              f"{summary['branches']['percent']:.2f}% branches")
    print(subprocess.check_output(["lean", "--version"], cwd=LEAN, text=True).strip())
    print(subprocess.check_output([clang, "--version"], text=True).splitlines()[0])
    destination.write_text(json.dumps(data, indent=2) + "\n")
    return report["totals"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="destination for the LLVM JSON summary")
    parser.add_argument("--lcov", type=Path, help="write generated function, line and branch hit counts")
    args = parser.parse_args()
    totals = measure(args.report, args.lcov)
    for label in ("functions", "branches", "lines"):
        metric = totals[label]
        print(f"Native generated C {label}: {metric['covered']}/{metric['count']} ({metric['percent']:.2f}%)")
        if not metric["covered"]:
            sys.exit(f"Empty native {label} profile")
