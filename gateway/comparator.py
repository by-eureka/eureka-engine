"""Comparator-backed verification for `verify_proof` (an extension over AXLE's API).

Comparator independently checks the formal statement and candidate using the harness template
and prebuilt Mathlib packages. Lean 4.35 and newer provide it through Lake with bubblewrap.
Older templates use the standalone Comparator with landrun. Both run in a transient systemd
user unit.

Settings (environment):
  COMPARATOR_ROOT       the harness checkout (default ~/eureka); its comparator/ build is used
  COMPARATOR_PACKAGES   prebuilt .lake/packages (default $COMPARATOR_ROOT/pool-packages-tapis)
  COMPARATOR_TEMPLATE   problem template (default $COMPARATOR_ROOT/examples/simple)
  COMPARATOR_TIMEOUT    seconds before the run is killed (default 1800)
  COMPARATOR_ENVIRONMENT  the environment matching the template (defaults to its bundled
                          toolchain version, or lean-4.33.0 for the standalone Comparator)

Standard library only.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("comparator")

REJECTIONS = (
    "Illegal axiom detected",
    "does not match between challenge and target",
    "theorem statement do not match",
    "constant kind don't match",
    "Const not found in solution",
    "Constant not found in solution",
    "Solution constant is not a theorem",
    "Solution constant is not a definition",
    "Lean default kernel rejects the solution",
    "Nanoda kernel rejected the solution",
)


def _bundled_environment(template: Path) -> str | None:
    try:
        toolchain = (template / "lean-toolchain").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    version = re.fullmatch(r"leanprover/lean4:v([0-9]+)\.([0-9]+)\.([0-9]+)", toolchain)
    if version and tuple(map(int, version.groups())) >= (4, 35, 0):
        return "lean-" + ".".join(version.groups())
    return None


@dataclass
class ComparatorConfig:
    root: Path
    packages: Path
    template: Path
    timeout: int
    environment: str
    bundled: bool = False

    @classmethod
    def from_env(cls) -> "ComparatorConfig":
        root = Path(os.environ.get("COMPARATOR_ROOT", Path.home() / "eureka")).expanduser()
        template = Path(os.environ.get("COMPARATOR_TEMPLATE", root / "examples/simple"))
        bundled_environment = _bundled_environment(template)
        return cls(
            root=root,
            packages=Path(os.environ.get("COMPARATOR_PACKAGES", root / "pool-packages-tapis")),
            template=template,
            timeout=int(os.environ.get("COMPARATOR_TIMEOUT", "1800")),
            environment=os.environ.get("COMPARATOR_ENVIRONMENT", bundled_environment or "lean-4.33.0"),
            bundled=bundled_environment is not None,
        )

    @property
    def binary(self) -> Path:
        return self.root / "comparator/.lake/build/bin/comparator"

    @property
    def lean4export(self) -> Path:
        return self.root / "comparator/.lake/packages/lean4export/.lake/build/bin/lean4export"

    def available(self) -> str | None:
        """None when Comparator can run here, else the reason it cannot."""
        if not self.bundled:
            for path in (self.binary, self.lean4export):
                if not path.is_file():
                    return f"missing {path} (run `lake build lean4export comparator` in {self.root / 'comparator'})"
        if not (self.packages / "mathlib").is_dir():
            return f"missing prebuilt packages at {self.packages}"
        if not (self.template / "config.json").is_file():
            return f"missing template at {self.template}"
        for tool in ("bwrap" if self.bundled else "landrun", "systemd-run", "lake"):
            if shutil.which(tool) is None:
                return f"{tool} is not in PATH"
        return None


@dataclass
class ComparatorResult:
    okay: bool
    verdict: str  # "accepted", "rejected", "error"
    report: str


def _prepare_sources(root: Path, path: str, timeout: int, formal_statement: str, content: str) -> tuple[str, str]:
    """Use the template's Lean parser to replace imports without elaborating the submitted code."""
    helper = Path(__file__).with_name("comparator_header.lean").resolve()
    proc = subprocess.run(["lean", "--run", str(helper)], cwd=root, env={**os.environ, "PATH": path},
                          input=json.dumps([formal_statement, content]) + "\n", capture_output=True, text=True,
                          timeout=timeout, check=True)
    challenge, solution = json.loads(proc.stdout)
    return challenge, solution


def run_comparator(cfg: ComparatorConfig, formal_statement: str, content: str,
                   theorem_names: list[str], definition_names: list[str]) -> ComparatorResult:
    """Judge `content` against `formal_statement` with Comparator, in a fresh template copy."""
    if not theorem_names and not cfg.bundled:
        return ComparatorResult(False, "error", "the formal statement declares no theorem")
    if not theorem_names and not definition_names:
        return ComparatorResult(False, "error", "the formal statement declares no theorem or definition hole")
    root = Path(tempfile.mkdtemp(prefix="comparator-", dir=os.environ.get("COMPARATOR_WORKDIR")))
    try:
        for name in ("lakefile.toml", "lake-manifest.json", "lean-toolchain", "Proofs.lean"):
            shutil.copy(cfg.template / name, root / name)
        path = f"{Path.home() / '.elan/bin'}:{Path.home() / '.local/bin'}:{os.environ.get('PATH', '')}"
        try:
            challenge, solution = _prepare_sources(root, path, cfg.timeout, formal_statement, content)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            detail = getattr(error, "stderr", None) or getattr(error, "stdout", None) or str(error)
            return ComparatorResult(False, "error", f"could not prepare Lean import headers: {detail[-65536:].strip()}")
        (root / "Proofs").mkdir()
        (root / "Proofs/Challenge.lean").write_text(challenge, encoding="utf-8")
        (root / "Proofs/Solution.lean").write_text(solution, encoding="utf-8")
        config = json.loads((cfg.template / "config.json").read_text())
        config["theorem_names"] = theorem_names
        config["definition_names"] = definition_names
        (root / "config.json").write_text(json.dumps(config, indent=4) + "\n")
        packages = root / ".lake/packages"
        packages.parent.mkdir()
        # A transient unit, so RuntimeMaxSec kills the whole process tree; it does not inherit
        # our environment, hence the explicit PATH.
        command = [
            "systemd-run", "--user", "--wait", "--pipe", "--quiet", "--collect",
            "--property=RestrictAddressFamilies=~AF_UNIX", f"--property=RuntimeMaxSec={cfg.timeout}",
            f"-EPATH={path}",
        ]
        if cfg.bundled:
            # Lake's inner sandbox hides /home and /tmp. Mount the packages
            # inside the project and prevent candidate code from changing them.
            packages.mkdir()
            verifier = [
                "bwrap", "--die-with-parent", "--bind", "/", "/", "--dev-bind", "/dev", "/dev",
                "--ro-bind", str(cfg.packages.resolve()), str(packages),
                "--", "lake", "comparator", "--config", "config.json",
            ]
        else:
            os.symlink(cfg.packages, packages)
            command.append(f"-ECOMPARATOR_LEAN4EXPORT={cfg.lean4export}")
            verifier = ["lake", "env", str(cfg.binary), "config.json"]
        command.extend(["--working-directory", str(root), "--", *verifier])
        proc = subprocess.run(command, capture_output=True, text=True, timeout=cfg.timeout + 60)
        text = proc.stdout + "\n" + proc.stderr
        report = text[-65536:].strip()
        if proc.returncode == 0 and "Your solution is okay!" in proc.stdout:
            return ComparatorResult(True, "accepted", report)
        rejected = any(marker in text for marker in REJECTIONS)
        build_error = "Building " in proc.stdout and ".lean:" in text and "error:" in text
        if "PANIC" not in text and (rejected or build_error):
            return ComparatorResult(False, "rejected", report)
        return ComparatorResult(False, "error", report)
    except subprocess.TimeoutExpired:
        return ComparatorResult(False, "error", f"Comparator did not finish within {cfg.timeout}s")
    finally:
        shutil.rmtree(root, ignore_errors=True)
