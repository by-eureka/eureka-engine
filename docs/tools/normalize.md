# normalize

Standardize Lean file formatting to prepare for other operations, especially `merge` operations. When section removal flattens a noncomputable section, Engine preserves noncomputability in the returned source. Use this tool to detect when a file is unusually structured, in which case other Axle operations may behave unexpectedly. When the execution budget expires during scoped notation expansion, Engine returns `LeanTimeout` and skips the remaining notations.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/normalize" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\nsection\ntheorem foo : 1 = 1 := rfl\nend", "environment": "lean-4.35.0"}' | jq
```

## Example Response

The surrounding `section` and `end` are gone from `content`. The theorem `foo` remains, and `normalize_stats.remove_sections` counts the two removed commands.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem foo : 1 = 1 := rfl\n",
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      },
      "normalize_stats": {
        "remove_sections": 2
      },
      "tool_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      }
    }
    ```

## Input Parameters

??? "`content` · str · required · Lean source code"
    The Lean source code to be processed by this tool.

??? "`normalizations` · list · List of normalizations to apply"
    Options: remove_sections, remove_opens, expand_decl_names, expand_scoped_notations, remove_duplicates, split_open_in_commands, normalize_module_comments, normalize_doc_comments. Default: remove_sections, remove_duplicates, split_open_in_commands.

??? "`failsafe` · bool · default: `True` · Return original if normalization fails"
    When true, return the original source if normalization introduces a new Lean error or changes a declaration that originally elaborated. Existing diagnostics may move with their source or disappear. The checks compare declaration names, types and definition values, including declarations emitted by custom commands. Defaults to true.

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

??? "`tool_messages` · dict · Messages from normalize tool"
    Messages from the normalize tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`content` · string · The normalized Lean code"
    The standardized code. May be identical to input if `failsafe` triggered.

??? "`timings` · dict · Execution timing breakdown"
    Timing information in milliseconds for various stages of processing.

??? "`normalize_stats` · dict · Count of each normalization applied"
    Maps normalization names to counts (e.g., `{"remove_sections": 2}`).

## Available Normalizations

??? "`remove_sections`"
    Flattens independent `section` and `namespace` blocks and qualifies their declaration names. Keeps the original scope of local notation, attributes, instances, variables and options. A block that contains a declaration emitted by a custom command also keeps its scope. A standalone `open` keeps its enclosing namespace or section. Request `remove_opens` as well to flatten blocks that rely only on opens the tool can remove. If a `noncomputable section` is removed, `noncomputable section` is re-inserted at the top of the file.

    **Before:**
    ```lean
    namespace MyNamespace
    noncomputable section MySection

    theorem foo : 1 = 1 := rfl

    end MySection
    end MyNamespace
    ```

    **After:**
    ```lean
    noncomputable section
    theorem MyNamespace.foo : 1 = 1 := rfl
    ```

??? "`remove_opens`"
    Removes `open` commands, both standalone commands and `open ... in` prefixes (including nested chains like `open A in open B in ...`). An open in scope for a Lean syntax quotation is kept so the quotation still resolves in its original context. An `open` that sits behind a non-`open` command (e.g. `def foo := 1 in open A`) is kept unchanged, with a tool warning.

    Removing `open` commands changes how names and notations resolve, so combine this with `expand_decl_names` and `expand_scoped_notations`; a tool warning is emitted when either is missing.

    **Before:**
    ```lean
    open Nat
    theorem foo : Nat.succ 0 = 1 := rfl

    open List in
    theorem bar : List.isEmpty ([] : List Nat) = Bool.true := rfl
    ```

    **After:**
    ```lean
    theorem foo : Nat.succ 0 = 1 := rfl

    theorem bar : List.isEmpty ([] : List Nat) = Bool.true := rfl
    ```

??? "`expand_decl_names`"
    Fully qualifies term references, including aliases and projected fields. Names are quoted for the local parser scope and use `_root_` when a binder or nearer namespace would capture the qualification. Member names in `open` and `export` lists stay relative to their namespace. Parser category names in syntax and macro declarations are kept as written.

    **Before:**
    ```lean
    open Option
    example (α : Type) (x : α) :
        Option.getD (some x) x = x := by
      simp [getD]
    ```

    **After:**
    ```lean
    open Option
    example (α : Type) (x : α) :
        Option.getD (Option.some x) x = x := by
      simp [Option.getD]
    ```

??? "`expand_scoped_notations`"
    Expands scoped notations (those brought in by `open`) into their underlying applications. This runs Lean's delaborator with notations disabled, so the expanded form uses function application and keeps the types of overloaded numerals. Combined with `expand_decl_names`, constant names in the output are fully qualified.

    Note: inside an expanded notation, all nested notations are stripped — including globals like +. This expander can be over-aggressive for notations whose body contains other, non-scoped notations.

    Note: the delaborator isn't guaranteed to round-trip cleanly — coercions, universe annotations, and a few other constructs are known trouble spots and may produce output that doesn't re-elaborate. Uncommon in practice, but keep `failsafe` on if correctness matters.

    **Before:**
    ```lean
    namespace MyNS
    scoped infix:65 " ⊹ " => HAdd.hAdd
    end MyNS

    open MyNS

    def x : Nat := (1 ⊹ 2) + 3
    ```

    **After:**
    ```lean
    namespace MyNS
    scoped infix:65 " ⊹ " => HAdd.hAdd
    end MyNS

    open MyNS

    def x : Nat := ( HAdd.hAdd  1  2 ) + 3
    ```

??? "`remove_duplicates`"
    Removes consecutive identical standalone `set_option` commands and repeated `open` commands that bring the same names into scope. A later command can change name resolution or reset an option. For example, opening `A` twice can also bring `A.A` into scope. Both opens stay in that case.

    **Before:**
    ```lean
    open _root_.Nat
    open _root_.Nat
    open List
    ```

    **After:**
    ```lean
    open _root_.Nat
    open List
    ```

??? "`split_open_in_commands`"
    Splits a chain of command-local opens into separate commands inside one section. The opens apply only to the original command, including when they enable scoped notation or instances. Each removed `in` counts as one split.

    **Before:**
    ```lean
    open Nat in
    theorem foo : succ 0 = 1 := rfl
    ```

    **After:**
    ```lean
    section
    open Nat
    theorem foo : succ 0 = 1 := rfl
    end
    ```

??? "`normalize_module_comments`"
    Converts module documentation comments (`/-! ... -/`) into regular block comments (`/- ... -/`). Module comments are typically used for file-level documentation.

??? "`normalize_doc_comments`"
    Converts documentation comments (`/-- ... -/`) into regular block comments (`/- ... -/`). Doc comments are typically attached to declarations to provide API documentation.

## Python API

Install `axiom-axle` and set the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway).

```python
import asyncio
import os
from axle import AxleClient

async def main():
    url = os.environ["AXLE_API_URL"]
    async with AxleClient(url=url) as client:
        result = await client.normalize(
            content=(
                'import Mathlib\n'
                'section\n'
                'theorem foo : 1 = 1 := rfl\n'
                'end'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.normalize(
        content=lean_code,
        environment="lean-4.35.0",
        normalizations=["remove_sections", "expand_decl_names"],  # Optional: specify which normalizations
        failsafe=True,  # Optional: return original if normalization fails
    )
    print(result.content)
    print(result.normalize_stats)
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Normalize a file
axle normalize theorem.lean --environment lean-4.35.0
# Normalize and save to file
axle normalize theorem.lean -o normalized.lean --environment lean-4.35.0
# Apply only specific normalizations
axle normalize theorem.lean --normalizations remove_sections,expand_decl_names --environment lean-4.35.0
# Pipeline usage
cat theorem.lean | axle normalize - --environment lean-4.35.0 | axle merge - other.lean --environment lean-4.35.0
# Disable failsafe to always return normalized output
axle normalize theorem.lean --no-failsafe --environment lean-4.35.0
```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
