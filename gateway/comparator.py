"""Comparator-backed verification for `verify_proof` (an extension over AXLE's API).

Lean FRO's Comparator is the gold-standard judge the harness in ~/eureka already uses: it builds
the formal statement and the candidate in landrun sandboxes, exports both environments and
replays the candidate through the kernel, so a proof that fools the elaborator cannot pass.
It runs on the host (it needs landrun and a systemd user session), on a fresh copy of the
harness's problem template, with the prebuilt Mathlib packages linked in.

Settings (environment):
  COMPARATOR_ROOT       the harness checkout (default ~/eureka); its comparator/ build is used
  COMPARATOR_PACKAGES   prebuilt .lake/packages (default $COMPARATOR_ROOT/pool-packages-tapis)
  COMPARATOR_TEMPLATE   problem template (default $COMPARATOR_ROOT/examples/simple)
  COMPARATOR_TIMEOUT    seconds before the run is killed (default 1800)
  COMPARATOR_ENVIRONMENT  the only environment whose toolchain matches the template (default lean-4.33.0)

Standard library only.
"""

import json
import logging
import os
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


@dataclass
class ComparatorConfig:
    root: Path
    packages: Path
    template: Path
    timeout: int
    environment: str

    @classmethod
    def from_env(cls) -> "ComparatorConfig":
        root = Path(os.environ.get("COMPARATOR_ROOT", Path.home() / "eureka")).expanduser()
        return cls(
            root=root,
            packages=Path(os.environ.get("COMPARATOR_PACKAGES", root / "pool-packages-tapis")),
            template=Path(os.environ.get("COMPARATOR_TEMPLATE", root / "examples/simple")),
            timeout=int(os.environ.get("COMPARATOR_TIMEOUT", "1800")),
            environment=os.environ.get("COMPARATOR_ENVIRONMENT", "lean-4.33.0"),
        )

    @property
    def binary(self) -> Path:
        return self.root / "comparator/.lake/build/bin/comparator"

    @property
    def lean4export(self) -> Path:
        return self.root / "comparator/.lake/packages/lean4export/.lake/build/bin/lean4export"

    def available(self) -> str | None:
        """None when Comparator can run here, else the reason it cannot."""
        for path in (self.binary, self.lean4export):
            if not path.is_file():
                return f"missing {path} (run `lake build lean4export comparator` in {self.root / 'comparator'})"
        if not (self.packages / "mathlib").is_dir():
            return f"missing prebuilt packages at {self.packages}"
        if not (self.template / "config.json").is_file():
            return f"missing template at {self.template}"
        for tool in ("landrun", "systemd-run", "lake"):
            if shutil.which(tool) is None:
                return f"{tool} is not in PATH"
        return None


@dataclass
class ComparatorResult:
    okay: bool
    verdict: str  # "accepted", "rejected", "error"
    report: str


def _strip_header(source: str) -> str:
    """Drop `import` lines: the template's module provides the imports (Mathlib)."""
    body = [line for line in source.splitlines() if not line.startswith("import ")]
    return "\n".join(body).strip() + "\n"


def run_comparator(cfg: ComparatorConfig, formal_statement: str, content: str,
                   theorem_names: list[str], definition_names: list[str]) -> ComparatorResult:
    """Judge `content` against `formal_statement` with Comparator, in a fresh template copy."""
    if not theorem_names:
        return ComparatorResult(False, "error", "the formal statement declares no theorem")
    root = Path(tempfile.mkdtemp(prefix="comparator-", dir=os.environ.get("COMPARATOR_WORKDIR")))
    try:
        for name in ("lakefile.toml", "lake-manifest.json", "lean-toolchain", "Proofs.lean"):
            shutil.copy(cfg.template / name, root / name)
        (root / "Proofs").mkdir()
        (root / "Proofs/Challenge.lean").write_text("import Mathlib\n\n" + _strip_header(formal_statement))
        (root / "Proofs/Solution.lean").write_text("import Mathlib\n\n" + _strip_header(content))
        config = json.loads((cfg.template / "config.json").read_text())
        config["theorem_names"] = theorem_names
        config["definition_names"] = definition_names
        (root / "config.json").write_text(json.dumps(config, indent=4) + "\n")
        (root / ".lake").mkdir()
        os.symlink(cfg.packages, root / ".lake/packages")
        path = f"{Path.home() / '.elan/bin'}:{Path.home() / '.local/bin'}:{os.environ.get('PATH', '')}"
        # A transient unit, so RuntimeMaxSec kills the whole process tree; it does not inherit
        # our environment, hence the explicit PATH.
        command = [
            "systemd-run", "--user", "--wait", "--pipe", "--quiet", "--collect",
            "--property=RestrictAddressFamilies=~AF_UNIX", f"--property=RuntimeMaxSec={cfg.timeout}",
            f"-EPATH={path}", f"-ECOMPARATOR_LEAN4EXPORT={cfg.lean4export}",
            "--working-directory", str(root), "--", "lake", "env", str(cfg.binary), "config.json",
        ]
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
