"""Generate reader-facing environment guides from the Engine catalog and pinned releases."""
import json
import re

LIBRARIES = {
    "cslib": ("CSLib", "Use CSLib for proofs that import its computer-science library."),
    "physlib": ("Physlib", "Choose Physlib for physics proofs that use Physlib or QuantumInfo."),
    "primegapslib": ("PrimeGapsLib", "Choose PrimeGapsLib for results in the PrimeGaps namespace. Its compiler is a release candidate."),
    "aeneas": ("Aeneas", "Use this environment to check Lean proofs for Rust programs translated by Aeneas."),
    "tauceti": ("TauCeti", "Use this environment for proofs that import the TauCeti library alongside Mathlib."),
}
LIBRARY_EXAMPLES = {
    "cslib": ("deterministic automata and their runs", "Cslib/Computability/Automata/DA/Basic.lean"),
    "physlib": ("the classical harmonic oscillator", "Physlib/ClassicalMechanics/HarmonicOscillator/Basic.lean"),
    "primegapslib": ("the prime-gap bound conditional on Bombieri–Vinogradov", "PrimeGaps/Bounded246.lean"),
    "aeneas": ("the eight-bit byte used in translated programs", "backends/lean/Aeneas/Data/Byte.lean"),
    "tauceti": ("integrality and torsion in the circle group", "TauCeti/Algebra/AddCircle.lean"),
}
MATHLIB = "https://github.com/leanprover-community/mathlib4"
PROOF = "theorem eureka_add_zero (n : Nat) : n + 0 = n := by simp"


def title(env):
    if env["repo_url"]:
        return LIBRARIES.get(env["name"], (env["name"], ""))[0]
    return "Lean " + env["lean_toolchain"].split(":v")[1] + " with Mathlib"


def directory(envs):
    parts = ["# Choose an environment", "",
             "Match the compiler in your project's `lean-toolchain` file, then match its library and Mathlib revision. For an existing Lake project, the Mathlib commit is the `rev` of the `mathlib` package in `lake-manifest.json`. A release candidate such as `4.33.0-rc1` has its own toolchain.", "",
             "Each page gives you the import header, an HTTP example and a pinned Docker worker where a release is recorded. You can check the [live hosted environments](https://by-eureka.org/v1/environments) without signing in.", ""]
    for heading, library in [("Lean with Mathlib", False), ("Specialist libraries", True)]:
        parts.extend([f"## {heading}", "", "| Environment | Lean compiler | Import header |", "| --- | --- | --- |"])
        for e in envs:
            if bool(e["repo_url"]) == library:
                imports = " · ".join(f"`{s}`" for s in e["imports"].splitlines())
                parts.append(f"| [{title(e)}]({e['name']}.md) | `{e['lean_toolchain'].split(':v')[1]}` | {imports} |")
        parts.append("")
    parts.extend(["## Start a proof", "",
                  "Use the [quickstart](../setup/quickstart.md) for the hosted service or [run a worker offline](../setup/docker.md). The [tool reference](../tools/index.md) applies across these environments."])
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
    if name in LIBRARY_EXAMPLES:
        subject, path = LIBRARY_EXAMPLES[name]
        parts.extend(["", f"Explore [{subject}]({repo}/blob/{env['revision']}/{path}) in the library revision used by this environment."])
    if env.get("excluded_modules"):
        parts.extend(["", "The generated umbrella omits modules whose declarations collide with Mathlib, along with modules that import them. To see the exact names for this deployment:", "",
                      "```bash", f"""curl -fsS https://by-eureka.org/v1/environments | jq '.[] | select(.name == "{name}") | .excluded_modules'""", "```"])
    proof = env["imports"] + "\n\n" + PROOF
    args = json.dumps({"environment":name,"content":proof},separators=(",",":"))
    parts.extend(["", "## Check a proof", "", "Save this as `Proof.lean` for the Docker or CLI example. The imports match the worker's preloaded header.", "",
                  "```lean", proof, "```", "", "With a [hosted API key](../setup/configuration.md#authentication), send the same proof as JSON:", "",
                  "```bash", "curl --fail-with-body -sS https://by-eureka.org/api/v1/check \\",
                  '  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \\',
                  f"  -d '{args}'", "```", "",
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
                      f"This pinned release contains {', '.join(platforms)}.", "",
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
