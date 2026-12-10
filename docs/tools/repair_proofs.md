# repair_proofs

Attempt to repair broken theorem proofs. Available repairs:

- `insert_sorries` — append `sorry` to proofs that end with goals still open
- `remove_extraneous_tactics` — truncate trailing tactics after the proof closes
- `apply_terminal_tactics` — try terminal tactics at each `sorry` and at each block left with goals open, including `case`, `next`, `cases`, `induction`, and tactic `match` branches
- `replace_unsafe_tactics` — replace `native_decide` with `decide +kernel`
- `remove_unknown_options` — strip `set_option` commands referencing an unknown option
- `enable_autoImplicit` — set `autoImplicit true` when a command needs auto-implicit binders
- `relax_defeq_transparency` — set `backward.isDefEq.respectTransparency false` when a command fails due to improper reducibility/transparency settings for implicit arguments (Lean ≥ 4.29 only)

If `repairs` is omitted, all of the above run. Pass an explicit list to limit which apply. See "Available Repairs" below for details on each pass.

Terminal tactics can repair proof sites written in a command macro invocation. When the site also supplies an unselected declaration or changing it changes a generated statement, the site stays in place. Generated declarations with separate proof arguments can be repaired independently, even when one name is a prefix of another.

When `names` or `indices` select declarations, an unknown option inside an unselected declaration stays in place. The worker can still remove file-level options and wrappers that cover a selected declaration. Errors in unselected code can keep `okay` false.

**Note on malformed commands:** Lean's parser silently discards source it cannot parse as a command (e.g., a stray `#fake_command`). Such text is dropped during the initial parse and never reaches `repair_proofs`. The reprinted output will not contain it. This is a property of Lean's parser, not `repair_proofs`.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/repair_proofs" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo : 1 = 1 := by\n  rfl\n  simp\n  omega", "environment": "lean-4.35.0", "names": ["foo"]}' | jq
```

## Example Response

The first `rfl` closes the goal. Engine removes the remaining tactics and returns `okay: true`. The applied repair appears in `repair_stats.remove_extraneous_tactics`. Select the generated theorem by name or index when the proof is written as a command macro argument. Arguments shared by multiple declarations stay in place.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem foo : 1 = 1 := by\n  rfl\n",
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      },
      "okay": true,
      "repair_stats": {
        "apply_terminal_tactics": 0,
        "enable_autoImplicit": 0,
        "insert_sorries": 0,
        "relax_defeq_transparency": 0,
        "remove_extraneous_tactics": 1,
        "remove_unknown_options": 0,
        "replace_unsafe_tactics": 0
      },
      "tool_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      }
    }
    ```

## Known Limitations

- The repair tool does not guarantee that repaired proofs will be semantically correct or complete
- Some repairs may introduce new errors or conflicts
- Complex proofs with multiple goals may require manual intervention
- The tool works best on simple, localized proof issues

## Input Parameters

??? "`content` · str · required · Lean source code"
    The Lean source code to be processed by this tool.

??? "`names` · list · Theorem names to process"
    Optional list of theorem names to process. If not specified, all theorems are processed.
    Performs a best-effort name resolution (e.g. `bar` resolves to `Foo.bar`) when no declaration
    matches the given name. When multiple declarations match, returns an error message listing the candidates.
    When `theorems_only` is `false`, these select over all declarations (not just theorems). Use the name returned by `extract_decls` to select an anonymous instance.

??? "`indices` · list · Theorem indices to process"
    Optional list of theorem indices to process (0-based). Indices refer to the declaration order in the submitted source, even when earlier edits move a declaration. Supports negative indices:
    `-1` is the last theorem, `-2` is second-to-last, etc.
    If not specified, all theorems are processed.
    When `theorems_only` is `false`, these select over all declarations (not just theorems).

??? "`theorems_only` · bool · default: `True` · Process theorems/lemmas only"
    If `true` (default), only `theorem`/`lemma` declarations are processed. Set to `false` to process all declaration kinds (`def`/`instance`/`abbrev`/`opaque`/etc). When `false`, `names` and `indices` select over all declarations rather than just theorems.

??? "`repairs` · list · default: `['remove_unknown_options', 'enable_autoImplicit', 'relax_defeq_transparency', 'insert_sorries', 'remove_extraneous_tactics', 'apply_terminal_tactics', 'replace_unsafe_tactics']` · List of repairs to apply"
    If not specified, all repairs are applied. See below for available repairs.

??? "`terminal_tactics` · list · default: `['grind']` · Tactics to try for closing goals"
    The `apply_terminal_tactics` repair tries these tactics in order and stops at the first success. Multiline tactics accept LF and CRLF. The edited source keeps the input file’s line endings. Defaults to `grind`.

??? "`mathlib_options` · bool · default: `False` · Enable Mathlib options"
    If true, enables conventional Mathlib options. This toggle sets `linter.mathlibStandardSet` to true, `autoImplicit` to false, `relaxedAutoImplicit` to false, and `pp.unicode.fun` to true. It also runs the `#lint` environment linters and reports their findings in `lean_messages`.

??? "`run_env_linters` · bool · default: `False` · Run environment linters"
    If true, runs the `#lint` environment linters (such as `docBlame`, `simpNF` and `unusedArguments`) on the file's declarations and reports their findings in `lean_messages`. It changes no Lean options. `mathlib_options` also runs them.

??? "`global_options` · dict · Lean option overrides"
    A dictionary of Lean options (JSON format), applied to everything the request parses and elaborates, on top of the defaults and the `mathlib_options` preset. For example, `{"maxHeartbeats": 400000}` raises the elaboration heartbeats budget.

    Each name must be a registered Lean option, and its value must match the type the option was declared with: a boolean, an integer, or a string.

    For pretty-printer overrides on the tools that pretty-print output, see `delab_options`.

??? "`ignore_imports` · bool · default: `True` · Ignore import mismatches"
    Controls import statement handling:

    - `true` (default): Ignore the imports in `content` and substitute the environment's default header. This uses the pre-built cached environment, so it is fast. The substituted code is returned in the `content` field.
    - `false`: Process the imports in `content` exactly as written. This is significantly slower (the cached environment cannot be reused) and may produce inconsistent or incorrect results if a required dependency such as `Mathlib.Tactic` is missing. A warning is returned in these cases. See the troubleshooting page for more details.

??? "`environment` · str · required · Lean environment or version"
    Choose the environment whose compiler and libraries match the project. Use the exact ID returned by `GET /v1/environments` on the gateway that will run the proof.

??? "`timeout_seconds` · number · default: `120` · Max execution time in seconds"
    Worker execution budget in seconds. Queueing can extend the total wait. The gateway defaults to 120 seconds and caps ordinary requests at 900 seconds unless the operator configures different limits.

## Output Fields

??? "`lean_messages` · dict · Messages from Lean compiler"
    Messages from the Lean compiler with `errors`, `warnings`, and `infos` lists.
    Errors here indicate invalid Lean code (syntax errors, type errors, etc.); an empty `errors` list means the code compiles.

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`tool_messages` · dict · Messages from repair_proofs tool"
    Messages from the repair_proofs tool with `errors`, `warnings`, and `infos` lists.

    Errors here are failed repairs: a repair was detected as necessary, but no successful change could fix it.

??? "`content` · string · Lean code with repair attempts applied"
    Check `okay` to see if repairs succeeded and the repaired code compiles.

??? "`timings` · dict · Execution timing breakdown"
    Timing information in milliseconds for various stages of processing.

??? "`repair_stats` · dict · Count of each repair type applied"
    Maps repair names to counts (e.g., `{"apply_terminal_tactics": 2}`).

    For `remove_extraneous_tactics`, each applied source edit counts once, even if several goals report the same redundant tactic. The repair keeps tactics that another goal uses.

??? "`okay` · bool · True if all repairs succeed and the repaired code compiles"
    `True` when all repairs succeed and the repaired code compiles; `False` otherwise. A failed repair is when a repair is detected as necessary but no successful change could fix it — e.g. a `sorry` that no terminal tactic could prove, or a `native_decide` that can't be safely replaced. Failed repairs are reported in `tool_messages.errors`.

## Available Repairs

??? "`remove_unknown_options`"
    Strips `set_option` references with an option name Lean doesn't recognize. Bare `set_option` commands are dropped entirely; `set_option ... in <inner>` gets unwrapped to just `<inner>` so the inner declaration / tactic / term is preserved. The worker rechecks the source after each batch to remove unknown options that were hidden inside another wrapper.

    **Bare command — dropped:**
    ```lean
    import Mathlib

    set_option fake_option true

    theorem foo : 1 = 1 := by rfl
    ```
    becomes
    ```lean
    import Mathlib

    theorem foo : 1 = 1 := by rfl
    ```

    **`set_option ... in <decl>` — unwrapped:**
    ```lean
    import Mathlib

    set_option fake_option true in
    theorem foo : 1 = 1 := by rfl
    ```
    becomes
    ```lean
    import Mathlib

    theorem foo : 1 = 1 := by rfl
    ```

??? "`enable_autoImplicit`"
    When a command fails because it relies on auto-implicit binders but `autoImplicit` is disabled in the current scope, this repair sets the innermost command-local `autoImplicit` option to `true` or adds `set_option autoImplicit true in` if the command has no such wrapper. Note that `autoImplicit` is already on by default, so this only affects code that explicitly turns it off.

??? "`relax_defeq_transparency`"
    Lean 4.29's `backward.isDefEq.respectTransparency` (default `true`) keeps `isDefEq` from unfolding reducible/instance definitions when unifying implicit arguments, breaking proofs that relied on it. Mathlib turns it off per-theorem. This repair updates the innermost command-local setting or adds `set_option backward.isDefEq.respectTransparency false in` when the fix gets the proof further (all errors resolved, or the first error appears later in the source). On environments without the option, the repair is a no-op.

    **Before:**
    ```lean
    import Mathlib

    open Finset in
    theorem pnat_card_Icc (a b : ℕ+) : #(Icc a b) = b + 1 - a := by
      rw [← Nat.card_Icc, ← PNat.map_subtype_embedding_Icc, card_map]
    ```

    **After (Lean ≥ 4.29):**
    ```lean
    import Mathlib

    set_option backward.isDefEq.respectTransparency false in
    open Finset in
    theorem pnat_card_Icc (a b : ℕ+) : #(Icc a b) = b + 1 - a := by
      rw [← Nat.card_Icc, ← PNat.map_subtype_embedding_Icc, card_map]
    ```

??? "`insert_sorries`"
    When a proof runs out of tactics with goals still open, this repair appends a `sorry` so the
    file compiles. `all_goals sorry` is used when more than one goal is left. A theorem emitted by a command macro can be selected when its tactic block is written in the invocation. Proof arguments shared by declarations stay in place.

    **Before:**
    ```lean
    theorem incomplete (n : Nat) : n + 0 = n ∧ n = n := by
      have h : n = n := rfl
      constructor
    ```

    **After:**
    ```lean
    theorem incomplete (n : Nat) : n + 0 = n ∧ n = n := by
      have h : n = n := rfl
      constructor
      all_goals sorry
    ```

    A proof written on a single line keeps it that way, with `;` as the separator:

    **Before:**
    ```lean
    theorem one_liner : True ∧ True := by constructor
    ```

    **After:**
    ```lean
    theorem one_liner : True ∧ True := by constructor; all_goals sorry
    ```

    An empty proof body is filled in the same way:

    **Before:**
    ```lean
    theorem empty_proof : True ∧ True := by
    ```

    **After:**
    ```lean
    theorem empty_proof : True ∧ True := by sorry
    ```

    Nested blocks that end at the same position each get a placeholder at their own indentation. A block aborted by a failing tactic is left unchanged.

??? "`remove_extraneous_tactics`"
    When a proof is already complete but has extra tactics afterward, this repair removes the extraneous tactics. Comments on retained tactics stay in place. Comments on the same line as a removed tactic are removed with it.

    **Before:**
    ```lean
    theorem extra_tactics : 1 = 1 := by
      rfl
      simp  -- This tactic is never reached
      omega
    ```

    **After:**
    ```lean
    theorem extra_tactics : 1 = 1 := by
      rfl
    ```

??? "`apply_terminal_tactics`"
    Tries terminal tactics wherever a proof is unfinished: in place of a `sorry`, and at the end of a tactic block that ran out of tactics with goals still open. Each open block gets its own repair. If the last tactic ends in a nested block, the repair continues the enclosing sequence on a new line at its original indentation. In multiline blocks, the added tactic follows comments attached to the preceding tactic. Multiline scripts and tactic sequences run together at each hole or open goal. When a site needs different scripts, the repair tries the candidates in order for each goal until one closes it. A proof inserted into a larger term stays inside the original hole. A hole can still be repaired if Lean finished elaborating it before reporting an error in the enclosing declaration.

    In `theorem foo : 1 = 1 := by sorry`, the proof is incomplete. This repair attempts to apply terminal tactics to complete the proof. The tactics to try can be customized via the `terminal_tactics` parameter (default: `["grind"]`).

    **Before:**
    ```lean
    theorem simple_eq : 1 + 1 = 2 := by
      sorry
    ```

    **After:**
    ```lean
    theorem simple_eq : 1 + 1 = 2 := by
      grind
    ```

    A block that ends with goals still open is closed:

    **Before:**
    ```lean
    theorem incomplete (n : Nat) : n + 0 = n ∧ n = n := by
      constructor
    ```

    **After:**
    ```lean
    theorem incomplete (n : Nat) : n + 0 = n ∧ n = n := by
      constructor; all_goals grind
    ```

??? "`replace_unsafe_tactics`"
    Replaces unsafe tactics with safer alternatives.

    Some tactics like `native_decide` use native code execution which can be unsafe. This repair replaces them with safer alternatives.

    **Before:**
    ```lean
    theorem check_prime : Nat.Prime 7 := by
      native_decide
    ```

    **After:**
    ```lean
    theorem check_prime : Nat.Prime 7 := by
      decide +kernel
    ```

## Python API

Install `axiom-axle` and set the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway).

```python
import asyncio
import os
from axle import AxleClient

async def main():
    url = os.environ["AXLE_API_URL"]
    async with AxleClient(url=url) as client:
        result = await client.repair_proofs(
            content=(
                'import Mathlib\n'
                'theorem foo : 1 = 1 := by\n'
                '  rfl\n'
                '  simp\n'
                '  omega'
            ),
            environment='lean-4.35.0',
            names=['foo'],
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    # Repair all theorems with all repairs
    result = await axle.repair_proofs(content=broken_code, environment="lean-4.35.0")

    # Repair specific theorems
    result = await axle.repair_proofs(
        content=broken_code,
        environment="lean-4.35.0",
        names=["broken_theorem"],
    )

    # Apply only specific repairs
    result = await axle.repair_proofs(
        content=broken_code,
        environment="lean-4.35.0",
        repairs=["remove_extraneous_tactics"],
    )

    # Use custom terminal tactics
    result = await axle.repair_proofs(
        content=broken_code,
        environment="lean-4.35.0",
        repairs=["apply_terminal_tactics"],
        terminal_tactics=["aesop", "simp", "rfl"],
    )

    print(result.content)
    print(result.repair_stats)
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Repair all theorems
axle repair-proofs broken.lean --environment lean-4.35.0
# Repair specific theorems
axle repair-proofs broken.lean --names main_theorem,helper --environment lean-4.35.0
# Apply only specific repairs
axle repair-proofs broken.lean --repairs remove_extraneous_tactics --environment lean-4.35.0
# Pipeline usage
cat broken.lean | axle repair-proofs - --environment lean-4.35.0 | axle check - --environment lean-4.35.0
```

## Related guides

- [Verify a candidate against a statement](../guides/verify-a-proof.md)
- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
