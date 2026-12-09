# have2lemma

Lift local proofs introduced by `have` into standalone lemmas. In Core Lean, the extracted declaration uses the `theorem` keyword. Local data, such as `have n := 2`, stays in place and produces a tool warning. Each generated declaration inherits the `open … in` and `set_option … in` scopes and the local instance from the `classical` tactic at the original site. Generated lemmas declare their own section variables and instances, and reconstructed calls match those binders. When notation parses differently at the generated declaration, Engine prints the underlying type. Lifted statements preserve the types of overloaded numerals, such as `(3 : Int)`. A minimized context retains resolved local references in copied tactics, including `clear` and `guard_hyp`.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/have2lemma" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo : 1 = 1 ∧ 2 = 2 := by\n  have h1 : 1 = 1 := by rfl\n  have h2 : 2 = 2 := by rfl\n  exact ⟨h1, h2⟩", "environment": "lean-4.35.0"}' | jq
```

## Example Response

The new top-level lemmas are `foo.h1` and `foo.h2`. Both have placeholders in this example. Their names are in `lemma_names`, and the original theorem's proof remains in `content`.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\n\nlemma foo.h1 : 1 = 1 := sorry\n\nlemma foo.h2 (h1 : 1 = 1) : 2 = 2 := sorry\n\ntheorem foo : 1 = 1 ∧ 2 = 2 := by\n  have h1 : 1 = 1 := by rfl\n  have h2 : 2 = 2 := by rfl\n  exact ⟨h1, h2⟩\n",
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": [
          "-:3:6-3:12: warning: declaration uses `sorry`\n",
          "-:5:6-5:12: warning: declaration uses `sorry`\n"
        ]
      },
      "lemma_names": [
        "foo.h1",
        "foo.h2"
      ],
      "tool_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      }
    }
    ```

## See Also

This tool is partially powered by [`extract_goal`](https://leanprover-community.github.io/mathlib4_docs/Mathlib/Tactic/ExtractGoal.html), a Mathlib tactic for extracting goals into standalone declarations.

## Input Parameters

??? "`content` · str · required · Lean source code"
    The Lean source code to be processed by this tool.

??? "`names` · list · Theorem names to process"
    Optional list of theorem names to process. If not specified, all theorems are processed.
    Performs a best-effort name resolution (e.g. `bar` resolves to `Foo.bar`) when no declaration
    matches the given name. When multiple declarations match, returns an error message listing the candidates.
    When `theorems_only` is `false`, these select over all declarations (not just theorems).

??? "`indices` · list · Theorem indices to process"
    Optional list of theorem indices to process (0-based). Supports negative indices:
    `-1` is the last theorem, `-2` is second-to-last, etc.
    If not specified, all theorems are processed.
    When `theorems_only` is `false`, these select over all declarations (not just theorems).

??? "`theorems_only` · bool · default: `True` · Process theorems/lemmas only"
    If `true` (default), only `theorem`/`lemma` declarations are processed. Set to `false` to process all declaration kinds (`def`/`instance`/`abbrev`/`opaque`/etc). When `false`, `names` and `indices` select over all declarations rather than just theorems.

??? "`include_have_body` · bool · default: `False` · Include proof bodies in extracted lemmas"
    If `true`, extracted lemmas include the original proof and the user-declared universes it needs. When context is minimized, this keeps local instances needed to elaborate copied tactics. Universes used only to elaborate tactics stay in scope for the lifted proof. If `false`, they use `sorry` as placeholder. Defaults to false.

    A proof that calls a declaration from its own recursive block stays in place. The tool reports a warning and still lifts independent proofs.

??? "`include_whole_context` · bool · default: `True` · Include whole context when extracting"
    If `true`, lemmas include all context variables. If `false`, attempts to minimize the context. Defaults to true.

??? "`reconstruct_callsite` · bool · default: `False` · Replace have statement with lemma call"
    If `true`, the original `have` is replaced with a call to the extracted lemma. The call passes retained local arguments, including implicit parameters used only in the copied proof. Names that coincide with keywords or local notation are quoted. Defaults to false.

??? "`verbosity` · number · default: `0` · Pretty-printer verbosity level (0-2)"
    Preset buckets of pretty-printer options, addressing the ambiguity problem described under `delab_options`:

    - `verbosity=0` (default): Standard pretty-printing options
    - `verbosity=1`: Robust options with additional explicitness
    - `verbosity=2`: Extra robust options with maximum explicitness (e.g. `pp.explicit=true`)

    **Rule of thumb:** If you encounter type inference errors in the output—especially involving coercions, casts, or polymorphic functions—try increasing the verbosity level. Do note that at `verbosity=2`, type signatures may become incredibly complex and unreadable, so it should be used sparingly.

    For finer-grained control over individual pretty-printer options, see `delab_options`, whose overrides apply on top of this preset.

??? "`delab_options` · dict · Pretty-printer option overrides"
    A dictionary of Lean pretty-printer options (JSON format), applied on top of the options this tool pretty-prints with. Only `pp.*` options are accepted.

    **Why override pretty-printer options?** Pretty-printed output can be ambiguous: the printed form loses information and fails to re-elaborate. Consider this example involving coercions:
    ```
    theorem explicit_coercion_test (n : ℕ) (hn : n > 0) : True := by
      have h : (∑ i : Fin n, (1 : ℝ) / (i.val + 1)) ≤ (harmonic n : ℝ) + 1 := by
        sorry
      trivial
    ```

    With default options, the coercion `(harmonic n : ℝ)` may be pretty-printed as `Rat.cast (harmonic n)`, losing the target type `ℝ`. This causes Lean to fail with errors like "failed to synthesize RatCast ℕ" because it can't infer the correct target type for the coercion. Setting `{"pp.explicit": true}` preserves the target type information and produces valid output.

    This is a known limitation of the Lean pretty-printer (for more details, see [this Zulip thread](https://leanprover.zulipchat.com/#narrow/stream/113488-general/topic/RFC.3A.20printing.20coercions.20with.20type.20ascriptions)).

    For preset buckets of suggested options, see the `verbosity` field (available on some tools).

??? "`reparse` · bool · default: `True` · Re-elaborate the transformed output"
    If `true` (default), the transformed content is re-elaborated. If `false`, re-elaboration is skipped. The resulting `lean_messages` is then returned empty.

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

    If the request sets `reparse=false`, the transformed output is not re-elaborated and this field is returned empty.

??? "`tool_messages` · dict · Messages from have2lemma tool"
    Messages from the have2lemma tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`content` · string · Lean code with have statements extracted as lemmas"
    The code with `have` statements lifted to top-level lemmas. Original theorems may reference these new lemmas. Goals whose statements depend on a local `where` declaration or a member of the same `mutual` block stay in place and produce a warning.

??? "`lemma_names` · list · Names of newly created lemmas"
    The qualified names of the generated lemmas, in source order. A lifted `have h` in `Demo.answer` becomes `Demo.answer.h`. If that name already exists, the tool tries `h_1`, `h_2` and so on.

??? "`timings` · dict · Execution timing breakdown"
    Timing information in milliseconds for various stages of processing.

## Python API

Install `axiom-axle` and set the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway).

```python
import asyncio
import os
from axle import AxleClient

async def main():
    url = os.environ["AXLE_API_URL"]
    async with AxleClient(url=url) as client:
        result = await client.have2lemma(
            content=(
                'import Mathlib\n'
                'theorem foo : 1 = 1 ∧ 2 = 2 := by\n'
                '  have h1 : 1 = 1 := by rfl\n'
                '  have h2 : 2 = 2 := by rfl\n'
                '  exact ⟨h1, h2⟩'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.have2lemma(
        content=lean_code,
        environment="lean-4.35.0",
        names=["main_theorem"],         # Optional
        include_have_body=False,        # Optional: use sorry instead
        include_whole_context=True,     # Optional
        reconstruct_callsite=False,     # Optional
        verbosity=0,                    # Optional: 0-2
    )
    print(result.content)
    print(result.lemma_names)  # ["main_theorem.h1", "main_theorem.h2"]
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Extract all have statements
axle have2lemma theorem.lean --environment lean-4.35.0
# Extract from specific theorems
axle have2lemma theorem.lean --names main_proof,helper --environment lean-4.35.0
# Include proof bodies in extracted lemmas
axle have2lemma theorem.lean --include-have-body --environment lean-4.35.0
# Reconstruct callsites (replace have with lemma call)
axle have2lemma theorem.lean --reconstruct-callsite --environment lean-4.35.0
# Skip context cleanup
axle have2lemma theorem.lean --no-include-whole-context --environment lean-4.35.0
# Pipeline usage
cat theorem.lean | axle have2lemma - --environment lean-4.35.0 | axle check - --environment lean-4.35.0
```

## Demo

When a tactic runs the same `have` in different proof contexts, Engine can lift a lemma for each context. With `reconstruct_callsite=true`, the shared call tries each lemma in order until one matches.

A proof written as a command macro argument can be lifted by the generated theorem's name or index. Goals generated inside the macro or shared by multiple declarations stay in place. With the default reparsing enabled, a proof that depends on an earlier declaration from the same invocation stays in place if copying it would cause a Lean error. Other lemmas lifted from ordinary declarations remain in the result.

### Options

There are three main options to discuss:

- `include_have_body`: Whether to include have bodies in extracted lemmas. If false, lemmas will use `sorry` instead. Defaults to false.
- `include_whole_context`: Whether to include the whole context (skip cleanup) when extracting have statements. Defaults to true.
- `reconstruct_callsite`: Whether to reconstruct the callsite (replace have statement with lemma call). Defaults to false.

#### Default behavior

Let's look at the simple following example.
```
theorem example_theorem (p q r : Prop) : p ∧ r → p ∨ q := by
  intro hpr
  have h1 : p := by simp_all
  have h2 : r := by simp_all
  left
  assumption
```
The default behavior sets `include_have_body=false`, `include_whole_context=true`, and `reconstruct_callsite=false`, giving us
```
lemma example_theorem.h1 (p q r : Prop) (hpr : p ∧ r) : p := sorry

lemma example_theorem.h2 (p q r : Prop) (hpr : p ∧ r) (h1 : p) : r := sorry

theorem example_theorem (p q r : Prop) : p ∧ r → p ∨ q := by
  intro hpr
  have h1 : p := by simp_all
  have h2 : r := by simp_all
  left
  assumption
```
Here,

- both generated lemmas are sorried out -- this is the result of `include_have_body=false`.
- in both lemmas, the entire local context is provided, which is the result of `include_whole_context=true`. This might include redundant variables -- in this case, `q` isn't relevant to the goal.
- the main theorem is left unchanged -- this is the result of `reconstruct_callsite=false`.

#### `include_have_body`

Set `include_have_body=true` to copy each proof into its generated lemma. For example, `answer.h` below uses the local definition `k` in its proof.

```lean
theorem answer (n : Nat) : n + 1 = n + 1 := by
  let k := n + 1
  have h : k = k := Eq.refl k
  exact h
```

The generated lemma introduces `k` before checking `Eq.refl k`. Other modules can use `answer.h n` to prove `n + 1 = n + 1`. Command-local settings such as `open Other in` also apply to each lifted lemma.

#### `include_whole_context`

The default includes the local context in the signature. Set `include_whole_context=false` to let Lean remove irrelevant parameters. In the example above with `example_theorem`, this removes `q` from both lemmas. When copying a proof, the tool also keeps the local declarations used by its elaborated proof term, including hypotheses a tactic selected by name or by `assumption`.

#### `reconstruct_callsite`

Our final option is the most intricate. Let's try enabling this option:
```
...

theorem example_theorem (p q r : Prop) : p ∧ r → p ∨ q := by
  intro hpr
  have h1 : p := example_theorem.h1 p q r hpr
  have h2 : r := example_theorem.h2 p q r hpr h1
  left
  assumption
```
Here, in the main theorem, we removed the body of the have statement, replacing it with an application of the lemmas we just generated!

**Why make this configurable?**

Let's make a very small change to our original proof. Instead of running `intro hpr`, we'll have Lean generate the name for us, and just run `intros`.
```
theorem example_theorem (p q r : Prop) : p ∧ r → p ∨ q := by
  intros
  have h1 : p := by simp_all
  ...
```
Now we'll run `have2lemma` again.
```
lemma example_theorem.h1 (p q r : Prop) (a : p ∧ r) : p := sorry

lemma example_theorem.h2 (p q r : Prop) (a : p ∧ r) (h1 : p) : r := sorry

theorem example_theorem (p q r : Prop) : p ∧ r → p ∨ q := by
  intros
  have h1 : p := sorry /- try using example_theorem.h1 here -/
  have h2 : r := sorry /- try using example_theorem.h2 here -/
  left
  assumption
```
Uh oh. What happened? Notice that when we run `intros`, we introduce a new hypothesis with type `p ∧ r` -- but we haven't given it a name! This means we can't ever refer to it explicitly (i.e., it is *inaccessible*). (This is a Lean quirk which can be disabled, but hygienic names are generally a good thing.) `have2lemma` automatically generated the name `a` in the lemmas, but we can't assign anything to it -- so our tool complains that we've encountered an inaccessible variable, and gives up.

### Summary

These configuration options provide some flexibility around usage, at the cost of correctness in some cases. Try to keep this in mind when generating bug reports -- some of these errors aren't fixable without significant effort.

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
