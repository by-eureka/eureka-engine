"""Measure the Lean worker's generated C in the unit, protocol and HTTP suites."""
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


def save_report(cov, profdata, build, suite, binary, extra_objects, generated, destination, lcov):
    profile = build / f"{suite}.profdata"
    raw = sorted(build.glob(f"{suite}-*.profraw"))
    if not raw:
        raise SystemExit(f"No native coverage profiles produced by the {suite} suite")
    subprocess.run([profdata, "merge", "-sparse", *raw, "-o", profile], check=True)
    inputs = [binary, *extra_objects, "-instr-profile", profile, *generated]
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
        print(f"{suite} {row['filename']}: {summary['functions']['percent']:.2f}% functions, "
              f"{summary['branches']['percent']:.2f}% branches")
    destination.write_text(json.dumps(data, indent=2) + "\n")
    for label in ("functions", "branches", "lines"):
        metric = report["totals"][label]
        print(f"Native {suite} generated C {label}: {metric['covered']}/{metric['count']} ({metric['percent']:.2f}%)")
        if not metric["covered"]:
            raise SystemExit(f"Empty native {suite} {label} profile")
    return report["totals"]


def measure(destination, lcov=None, *, protocol_report=None, protocol_lcov=None, http_report=None, http_lcov=None):
    clang = tool("CC", "clang")
    profdata = tool("LLVM_PROFDATA", "llvm-profdata")
    cov = tool("LLVM_COV", "llvm-cov")
    prefix = Path(subprocess.check_output(["lean", "--print-prefix"], cwd=LEAN, text=True).strip())
    libs = prefix / "lib/lean"
    # Enumerate from the source tree so missing or untested modules cannot disappear.
    sources = sorted([*LEAN.glob("*.lean"), *(LEAN / "EurekaEngine").rglob("*.lean")])
    tests = sorted((LEAN / "Tests").rglob("*.lean"))
    generated = [IR / src.relative_to(LEAN).with_suffix(".c") for src in sources]
    profile_flag = "-fprofile-instr-generate"
    coverage_flags = [profile_flag, "-fcoverage-mapping"]
    unit_profile = "unit-%p.profraw"
    if sys.platform == "linux":
        # The subprocess peers and strict workers can both exit without running exit handlers.
        coverage_flags += ["-mllvm", "-runtime-counter-relocation"]
        unit_profile = "unit-%p%c.profraw"
    with tempfile.TemporaryDirectory(prefix="eureka-native-coverage-") as tmp:
        build = Path(tmp)
        worker = []
        unit = []
        entry = build / "Main.o"
        for source in sources + tests:
            relative = source.relative_to(LEAN)
            generated_code = IR / relative.with_suffix(".c")
            if not generated_code.is_file():
                raise SystemExit(f"Missing {generated_code}. Run lake build and lake test in lean/ first.")
            obj = build / relative.with_suffix(".o")
            obj.parent.mkdir(parents=True, exist_ok=True)
            flags = coverage_flags if source in sources else []
            subprocess.run([clang, "-O0", "-I", prefix / "include", *flags, "-c", generated_code, "-o", obj], check=True)
            if source in tests:
                unit.append(obj)
            elif obj != entry:
                worker.append(obj)
        suffix = ".dylib" if sys.platform == "darwin" else ".so"
        runtime = sorted(libs.glob("libleanshared*" + suffix))
        links = [f"-Wl,-rpath,{libs}", *runtime, libs / ("libInit_shared" + suffix), "-lm"]
        binary = build / "unit-tests"
        subprocess.run([clang, profile_flag, *worker, *unit, "-o", binary, *links], check=True)
        env = {**os.environ, "LEAN_SYSROOT": str(prefix)}
        unit_env = {**env, "LLVM_PROFILE_FILE": str(build / unit_profile)}
        for suite in ("engine", "proof-checks"):
            subprocess.run([binary, "--suite", suite], env=unit_env, check=True)
        # Merge both unit groups and include Main, which neither group starts.
        totals = save_report(cov, profdata, build, "unit", binary, ["-object", entry], generated, destination, lcov)
        if protocol_report or http_report:
            executable = build / "engine-worker"
            subprocess.run([clang, profile_flag, *worker, entry, "-o", executable, *links], check=True)
            suites = (
                ("protocol", protocol_report, protocol_lcov, ["tests.integration.worker_protocol"]),
                ("http", http_report, http_lcov,
                 ["tests.integration.proof_contract", "tests.integration.pool_recovery"]),
            )
            for suite, report, lcov_path, modules in suites:
                if report is None:
                    continue
                # Continuous profiles survive strict children and workers killed by the pool.
                subprocess.run([sys.executable, "-m", "unittest", "-v", *modules], cwd=LEAN.parent, check=True,
                               env={**env, "EUREKA_TEST_WORKER": str(executable),
                                    "LLVM_PROFILE_FILE": str(build / f"{suite}-%p%c.profraw")})
                save_report(cov, profdata, build, suite, executable, [], generated, report, lcov_path)
    print(subprocess.check_output(["lean", "--version"], cwd=LEAN, text=True).strip())
    print(subprocess.check_output([clang, "--version"], text=True).splitlines()[0])
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="destination for the unit LLVM JSON summary")
    parser.add_argument("--lcov", type=Path, help="write unit generated function, line and branch hit counts")
    parser.add_argument("--protocol-report", type=Path, help="also run the real worker protocol suite and save its JSON")
    parser.add_argument("--protocol-lcov", type=Path, help="write the real protocol suite's LCOV report")
    parser.add_argument("--http-report", type=Path, help="also run the HTTP proof and recovery suites and save their JSON")
    parser.add_argument("--http-lcov", type=Path, help="write the HTTP suites' LCOV report")
    args = parser.parse_args()
    if args.protocol_lcov and not args.protocol_report:
        parser.error("--protocol-lcov requires --protocol-report")
    if args.http_lcov and not args.http_report:
        parser.error("--http-lcov requires --http-report")
    measure(args.report, args.lcov, protocol_report=args.protocol_report, protocol_lcov=args.protocol_lcov,
            http_report=args.http_report, http_lcov=args.http_lcov)
