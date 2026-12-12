# simplify_theorems

Simplify theorem proofs by removing unnecessary tactics and cleaning up code. Each accepted edit preserves the types of affected declarations, the values of named definitions, and the completeness of finished proofs, including later callers in the file. Proofs can keep or shed existing nonstandard axiom dependencies. Existing Lean errors can remain in the output. A generated theorem can be selected by name or index to simplify a proof written in its command macro invocation. Shared or generated proof syntax stays in place.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/simplify_theorems" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo : 1 = 1 := by rfl <;> rfl", "environment": "lean-4.35.0", "names": ["foo"]}' | jq
```

## Example Response

The proof of `foo` becomes `by rfl`. In `simplification_stats`, `remove_unused_tactics` is 1.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem foo : 1 = 1 := by rfl\n",
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      },
      "simplification_stats": {
        "apply_linter_hints": 0,
        "apply_try_this": 0,
        "remove_unused_haves": 0,
        "remove_unused_tactics": 1,
        "rename_unused_vars": 0
      },
      "tool_messages": {
        "errors": [],
        "infos": [
          "simplify_theorems completed in 2 iterations"
        ],
        "warnings": []
      }
    }
    ```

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

??? "`simplifications` · list · List of simplifications to apply"
    If not specified, a default set is applied: `remove_unused_tactics`, `rename_unused_vars`, and `remove_unused_haves`. See below for available simplifications.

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

??? "`tool_messages` · dict · Messages from simplify_theorems tool"
    Messages from the simplify_theorems tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`content` · string · Lean code with simplified theorem proofs"
    May be shorter and cleaner than input.

??? "`timings` · dict · Execution timing breakdown"
    Timing information in milliseconds for various stages of processing.

??? "`simplification_stats` · dict · Count of each simplification type applied"
    Maps simplification names to counts (e.g., `{"remove_unused_tactics": 3}`).

## Available Simplifications

??? "`remove_unused_tactics`"
    Removes tactics that don't contribute to the proof.

    Both `by rfl <;> rfl` and `by skip; rfl` can simplify to `by rfl`. Removing a standalone tactic also removes its empty line. A comment on that line keeps the proof's indentation. For example, `by skip /- note -/; rfl` becomes `by /- note -/ rfl`.

??? "`remove_unused_haves`"
    Removes unused `have` statements.

    ```lean
    theorem foo (a b : Nat) :
        a ≤ a + b := by
      have h : a + 0 ≤ a + b := by
        apply Nat.add_le_add_left ;
        exact Nat.zero_le _
      simp
    ```

    In the above theorem, `h` is useless and should be removed.

??? "`rename_unused_vars`"
    Replaces an unused parameter name with `_`. For example, `theorem triv (arg : ℕ) : True := trivial` can become `theorem triv (_ : ℕ) : True := trivial`. Both versions accept a positional call such as `triv 0`.

    If the submitted file calls `triv (arg := 0)`, the simplifier keeps the name `arg`. Other unused parameters can still be renamed.

??? "`apply_try_this`"
    Applies the suggestions tactics offer.

    In `theorem foo (a : Nat) : a + 0 = a := by simp?`, the `simp?` reports `Try this: simp only [add_zero]`, and so is replaced by that.

??? "`apply_linter_hints`"
    Removes unused arguments reported by Lean's simp argument linter. The simplifier keeps comments around the argument and its comma, including in multiline lists.

    In `theorem foo (a : Nat) : a + 0 = a := by simp [Nat.mul_one]`, the linter reports `Nat.mul_one` as unused and the simplifier removes it from the list.

<!-- Not functional
#### `simplify_have_exact`
```
theorem h₁ : (5 : ℝ) ≤ Real.sqrt 26 := by
  have h : 5 ≤ Real.sqrt 26 := by apply Real.le_sqrt_of_sq_le ; norm_num
  exact h
```
In `h₁`, the `have` statement, followed by `exact` is redundant. The goal can just be proved directly:
```
theorem h₁ : (5 : ℝ) ≤ Real.sqrt 26 := by
  apply Real.le_sqrt_of_sq_le ; norm_num
```
However, this causes problems with indentation and formatting that cannot be easily fixed, so this has been disabled for now.

#### `remove_unnecessary_seq_focus`
```
theorem h₁ : (5 : ℝ) ≤ Real.sqrt 26 := by
  apply Real.le_sqrt_of_sq_le <;>
  norm_num
```
In `h₁`, the `<;>` sequence is bad style, and should be removed or replaced with `;`.
However, in the following example, even though the linter generates the same warning, it is in fact unsound to replace `<;>` with `;`.
```
theorem ref : 1 = 1 ∨ False := by
  (try left <;>
    try rfl)
```
-->

<!--
### Unsupported Features

#### `remove_unnecessary_rw_simp_arg`
In `theorem triv : 1 = 1 := by simp [Nat.add_assoc]`, the `Nat.add_assoc` argument is unnecessary and can be removed.

However, the linter is not always correct, which can sometimes result in the simplification being unsound.

#### `replace_unnecessary_simpa`
It's generally seen as bad style to use `simpa` when `simp` would suffice. This generates the linter warning "try 'simp' instead of 'simpa'". However, this doesn't always work, and also I don't really see the benefit in this simplification.

#### `remove_redundant_have`
```
theorem duh (h : 1 + 4 = 5) : 1 = 1 := by
  have h' : 1 + 4 = 5 := h
  have h'' : 1 + 4 = 5 ∨ False := by left; exact h'
  rfl
```
In this theorem, `h'` is obvious -- it's the exact same as `h`, so we should remove it. However, this has not been implemented because it also requires renaming any occurrences of `h'`. This gets a little messy because we are now dealing with local variables, which are not unique (unlike global constants). Punting for now.

-->

## Python API

Install `axiom-axle` and set the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway).

```python
import asyncio
import os
from axle import AxleClient

async def main():
    url = os.environ["AXLE_API_URL"]
    async with AxleClient(url=url) as client:
        result = await client.simplify_theorems(
            content=(
                'import Mathlib\n'
                'theorem foo : 1 = 1 := by rfl <;> rfl'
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
    # Simplify all theorems with all simplifications
    result = await axle.simplify_theorems(content=lean_code, environment="lean-4.35.0")

    # Simplify specific theorems
    result = await axle.simplify_theorems(
        content=lean_code,
        environment="lean-4.35.0",
        names=["complex_theorem"],
    )

    # Apply only specific simplifications
    result = await axle.simplify_theorems(
        content=lean_code,
        environment="lean-4.35.0",
        simplifications=["remove_unused_tactics"],
    )

    print(result.content)
    print(result.simplification_stats)
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Simplify all theorems
axle simplify-theorems complex.lean --environment lean-4.35.0
# Simplify specific theorems
axle simplify-theorems complex.lean --names main_theorem,helper --environment lean-4.35.0
# Apply only specific simplifications
axle simplify-theorems complex.lean --simplifications remove_unused_tactics --environment lean-4.35.0
# Pipeline usage
cat complex.lean | axle simplify-theorems - --environment lean-4.35.0 | axle check - --environment lean-4.35.0
```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
