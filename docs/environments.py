"""Generate reader-facing environment guides from the Engine catalog and pinned releases."""
import json
from pathlib import Path
import re
import shlex

LIBRARIES = {
    "cslib": ("CSLib", "Use CSLib for proofs that import its computer-science library."),
    "physlib": ("Physlib", "Choose Physlib for physics proofs that use Physlib or QuantumInfo."),
    "primegapslib": ("PrimeGapsLib", "Choose PrimeGapsLib for results in the PrimeGaps namespace. Its compiler is a release candidate."),
    "aeneas": ("Aeneas", "Use this environment to check Lean proofs for Rust programs translated by Aeneas."),
    "tauceti": ("TauCeti", "Use this environment for proofs that import the TauCeti library alongside Mathlib."),
}
LIBRARY_EXAMPLES = {
    "cslib": ("deterministic automata and their runs", "Cslib/Computability/Automata/DA/Basic.lean",
              "After one input symbol, a deterministic automaton is in the state reached by its first transition. The proof unfolds one step of the run and uses its initial state."),
    "physlib": ("the classical harmonic oscillator", "Physlib/ClassicalMechanics/HarmonicOscillator/Basic.lean",
                "Physlib derives a positive angular frequency from the oscillator's mass and spring constant. Use that fact to show its square is positive."),
    "primegapslib": ("the prime-gap bound conditional on Bombieri–Vinogradov", "PrimeGaps/Bounded246.lean",
                     "Assuming Bombieri–Vinogradov, the library gives a pair of primes at distance at most 246 beyond any threshold. Apply the result at 100. The hypothesis stays explicit in the theorem."),
    "aeneas": ("the eight-bit byte used in translated programs", "backends/lean/Aeneas/Data/Byte.lean",
               "An Aeneas byte holds eight bits. Converting 256 to a byte wraps to zero. Lean can decide this equality by computing the byte's value."),
    "tauceti": ("integrality and torsion in the circle group", "TauCeti/Algebra/AddCircle.lean",
                "On the rational circle, taking two half-turns returns to zero. TauCeti reduces the group equation to rational arithmetic, which `norm_num` discharges."),
}
MATHLIB = "https://github.com/leanprover-community/mathlib4"
PROOF = "theorem eureka_add_zero (n : Nat) : n + 0 = n := by simp"


def title(env):
    if env["repo_url"]:
        return LIBRARIES.get(env["name"], (env["name"], ""))[0]
    return "Lean " + env["lean_toolchain"].split(":v")[1] + " with Mathlib"


def download_size(release):
    return " · ".join(
        f"{size / 1024**3:.1f} GiB (`{platform}`)"
        for platform, size in release.get("compressed_layer_bytes", {}).items()
    )


def directory(envs, releases):
    parts = ["# Choose an environment", "",
             "Choose the Lean compiler your project uses, then compare its Mathlib commit and any specialist library. Each guide includes a proof, the imports it needs, and commands to run it locally or over HTTP.", "",
             "## Match an existing project", "",
             "Run these commands from the Lake project that imports Mathlib. The first prints the compiler toolchain. The second prints the resolved Mathlib commit from the lockfile.", "",
             "```bash", "cat lean-toolchain", """jq -er '.packages[] | select(.name == "mathlib") | .rev' lake-manifest.json""", "```", "",
             "Match the start of the commit to the Mathlib column below. Each link opens the full revision shipped in that worker. If you are working in the Mathlib repository itself, use `git rev-parse HEAD` for its checked-out revision. A release candidate such as `4.33.0-rc1` has its own compiler.", "",
             "The download column shows the compressed image layers for an empty Docker cache. Docker can reuse layers you already have. [Plan for the download](../setup/docker.md#plan-for-the-download).", ""]
    for heading, library in [("Lean with Mathlib", False), ("Specialist libraries", True)]:
        parts.extend([f"## {heading}", "", "| Environment | Lean compiler | Mathlib in image | Import header | Download |", "| --- | --- | --- | --- | --- |"])
        for e in envs:
            if bool(e["repo_url"]) == library:
                imports = " · ".join(f"`{s}`" for s in e["imports"].splitlines())
                release = releases.get(e["name"])
                mathlib = "Awaiting image"
                if release:
                    commit = release["mathlib_commit"]
                    mathlib = f"[`{commit[:12]}`]({MATHLIB}/tree/{commit})"
                size = download_size(release or {}) or "Pending"
                parts.append(f"| [{title(e)}]({e['name']}.md) | `{e['lean_toolchain'].split(':v')[1]}` | {mathlib} | {imports} | {size} |")
        parts.append("")
    parts.extend(["## Start a proof", "",
                  "Use the [quickstart](../setup/quickstart.md) for the hosted service or [run a worker offline](../setup/docker.md). The [live catalog](https://by-eureka.org/v1/environments) lists workers the hosted gateway currently serves. If your project pins another Mathlib commit, checking it in a listed worker tests compatibility with that worker's revision.", "",
                  "For the Lean compiler and Beam's interactive tools, [choose a public Beam image](../guides/lean-beam.md#choose-your-toolchain). Its release tags follow the toolchains Beam builds upstream."])
    return "\n".join(parts) + "\n"


def environment_page(env, release, envs):
    name = env["name"]
    tc = env["lean_toolchain"]
    version = tc.split(":v")[1]
    intro = LIBRARIES.get(name, ("", f"Use this environment for projects built with Lean {version} and the Mathlib revision below."))[1]
    parts = [f"# {title(env)}", "", intro, "", "## Environment", "",
             "| Setting | Value |", "| --- | --- |", f"| Environment ID | `{name}` |",
             f"| Lean toolchain | `{tc}` |"]
    math = (env.get("mathlib") or {}).get("rev") or env.get("mathlib_rev")
    if math and (not release or math != release["mathlib_commit"]):
        parts.append(f"| Catalog Mathlib revision | [{math}]({MATHLIB}/tree/{math}) |")
    if env["repo_url"]:
        repo = env["repo_url"].removesuffix(".git")
        rev = env["revision"]
        parts.append(f"| Library source | [{rev}]({repo}/tree/{rev}) |")
        if env.get("subdir"):
            parts.append(f"| Lake project | [{env['subdir']}]({repo}/tree/{rev}/{env['subdir']}) |")
    if release:
        rev = release["mathlib_commit"]
        parts.append(f"| Mathlib in the pinned image | [{rev}]({MATHLIB}/tree/{rev}) |")
    library_example = LIBRARY_EXAMPLES.get(name)
    if library_example:
        subject, path, explanation = library_example
        parts.extend(["", f"Explore [{subject}]({repo}/blob/{env['revision']}/{path}) in the library revision used by this environment."])
    if env.get("excluded_modules"):
        parts.extend(["", "The generated umbrella omits modules whose declarations collide with Mathlib, along with modules that import them. To see the exact names for this deployment:", "",
                      "```bash", f"""curl -fsS "$AXLE_API_URL/v1/environments" | jq '.[] | select(.name == "{name}") | .excluded_modules'""", "```"])
    proof = env["imports"] + "\n\n" + PROOF
    parts.extend(["", "## Check a proof", ""])
    if library_example:
        proof = (Path(__file__).parent / "examples" / f"{name}.lean").read_text().rstrip()
        parts.extend([explanation, ""])
    args = json.dumps({"environment": name, "content": proof}, ensure_ascii=False, separators=(",", ":"))
    parts.extend(["Save this as `Proof.lean`. The imports match the worker's preloaded header.", "",
                  "```lean", proof, "```", "", "With the [AXLE CLI configured](../setup/cli-reference.md), check the file:", "",
                  "```bash", f"axle check Proof.lean --environment {name}", "```",
                  "", "With the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway) set, send the same proof as JSON.", "",
                  "```bash", 'curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \\',
                  '  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \\',
                  f"  -d {shlex.quote(args)}", "```", "",
                  "The response should have `okay: true`, an empty `failed_declarations` list, and "
                  f"`info.environment` set to `{name}`."])
    if release:
        digest = release["index_digest"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}",digest) or release["toolchain"] != tc or release["project_revision"] != env.get("revision"):
            raise ValueError(f"Release metadata does not match {name}")
        platforms = release["platforms"]
        flags = f" --platform {platforms[0]}" if len(platforms) == 1 else ""
        parts.extend(["", "## Pull the worker", "",
                      "Sign in with a Docker Hub account that can pull `debganguly/eureka-engine`. "
                      f"This pinned release supports {', '.join(platforms)}.", ""])
        size = download_size(release)
        if size:
            parts.extend([f"With an empty cache, the compressed layers total {size}. [Download and disk usage](../setup/docker.md#plan-for-the-download).", ""])
        parts.extend([
                      "```bash", f"IMAGE=debganguly/eureka-engine@{digest}",
                      f'docker pull{flags} "$IMAGE"',
                      """jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |""",
                      f'  docker run --rm -i --network none --pull never{flags} "$IMAGE"', "```", "",
                      "After the ready event, look for `result.okay` in the reply to `local-1`. "
                      "[Worker protocol and Mac instructions](../setup/docker.md)"])
    parts.extend(["", "## Related guides", "",
                  "- [Choose another environment](index.md)", "- [Verify a candidate against a statement](../guides/verify-a-proof.md)"])
    for other in envs:
        if other["name"] != name and other["lean_toolchain"] == tc:
            parts.append(f"- [{title(other)}]({other['name']}.md) uses the same compiler.")
    return "\n".join(parts) + "\n"
