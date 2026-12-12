# extract_theorems

!!! warning "Deprecated"
    `extract_theorems` is deprecated and will be removed in a future release. Use [`extract_decls`](extract_decls.md) instead, which supports all declaration kinds (def, theorem, lemma, abbrev, instance, structure, etc.).

Split a file containing one or more theorems into smaller units, each containing a single theorem along with any required dependencies. The returned source keeps custom commands that leave scoped notation active, run an attribute or export command, register a declaration alias, or change a rule directly in the default simp set or an imported named simp set. It includes declarations targeted by those commands.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/extract_theorems" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo : 1 = 1 := rfl", "environment": "lean-4.35.0"}' | jq
```

## Example Response

Look up `foo` in `documents`. Its `declaration` field is the theorem itself, and `content` also includes the import needed to check it. For a new integration, use [extract_decls](extract_decls.md) to inspect definitions as well as theorems.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem foo : 1 = 1 := rfl\n",
      "documents": {
        "foo": {
          "content": "import Mathlib\n\ntheorem foo : 1 = 1 := rfl",
          "declaration": "theorem foo : 1 = 1 := rfl",
          "declaration_messages": {
            "errors": [],
            "infos": [],
            "warnings": []
          },
          "end_line_pos": 2,
          "external_syntactic_dependencies": [
            "rfl"
          ],
          "external_type_dependencies": [
            "Eq",
            "Nat",
            "OfNat.ofNat",
            "instOfNatNat"
          ],
          "external_value_dependencies": [
            "rfl",
            "Nat",
            "OfNat.ofNat",
            "instOfNatNat"
          ],
          "index": 0,
          "is_sorry": false,
          "kind": "theorem",
          "line_pos": 2,
          "local_syntactic_dependencies": [],
          "local_type_dependencies": [],
          "local_value_dependencies": [],
          "proof_length": 0,
          "signature": "theorem foo : 1 = 1",
          "tactic_counts": {},
          "term_depth": 4,
          "theorem_messages": {
            "errors": [],
            "infos": [],
            "warnings": []
          },
          "tokens": [
            "theorem",
            "foo",
            ":",
            "1",
            "=",
            "1",
            ":=",
            "rfl"
          ],
          "type": "1 = 1",
          "type_depth": 5,
          "type_hash": 1326858781,
          "unfolded_type_hash": 1326858781
        }
      },
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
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

??? "`content` · string · Processed Lean code"
    The Lean code that was actually processed. May differ from input if `ignore_imports=true` caused header injection.

??? "`source_map` · dict · optional · Body coordinates after import substitution"
    Present when the default header replaced the input header. The same Lean body starts at `input` in the request and at `content` in the processed result. Each position has a 1-based `line` and a 0-based `column` counted in Unicode characters. Positions before the body in the processed header cannot be mapped to the input.

??? "`lean_messages` · dict · Messages from Lean compiler"
    Messages from the Lean compiler with `errors`, `warnings`, and `infos` lists.
    Errors here indicate invalid Lean code (syntax errors, type errors, etc.); an empty `errors` list means the code compiles.

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`tool_messages` · dict · Messages from extraction tool"
    Messages from the extraction tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`documents` · dict · Theorem names mapped to self-contained documents"
    Dictionary mapping theorem names to self-contained Lean code documents. Each key is a theorem name, and the value is a self-contained breakdown of the theorem, including a content field containing that theorem plus all dependencies it needs (imports, definitions, etc.). The source includes declarations that introduce namespaces used by opens in commands, terms, and tactics. Declarations named by a term-local open list, hiding clause, or renaming clause are included even if the proof body never refers to them. The source also includes inferred instances used during elaboration, such as in a `guard_expr` tactic. The type and value dependency lists describe the elaborated declaration. If Lean rejects a declaration because its name is already in use, its document includes the source and diagnostic, an empty `type`, and null type hashes. With elaboration, named declarations emitted by command macros appear under their resolved names. Generated names use their qualified spelling and a numbered suffix when needed. Their declaration and signature fields render the expanded declaration. Source positions and standalone content use the original macro invocation. Diagnostics shared by several declarations remain in lean_messages.

??? "`timings` · dict · Execution timing breakdown"
    Timing information in milliseconds for various stages of processing.

## Document Fields

Each document in the `documents` dictionary contains the fields below. Local dependencies on hygienic declarations generated by command macros use the same keys as `documents`.

??? "`kind` · str · The kind of declaration"
    The kind of the declaration. For `extract_theorems`, this is always `"theorem"`. For `extract_decls`, possible values are: `theorem`, `def`, `abbrev`, `axiom`, `opaque`, `structure`, `class`, `class inductive`, `inductive`, `instance`, `example`, `unknown`.

??? "`declaration` · str · The declaration source code"
    The written declaration source. For a declaration emitted by a command macro, this field shows the expanded declaration when Lean can format it. Use `content` to replay the original invocation and its scope.

??? "`content` · str · Standalone content including declaration and dependencies"
    Save this source as a Lean file and compile it in the same environment. It includes the declaration, its local dependencies and their scope. This includes namespace and open changes made by command macros. Earlier attributes and notation can also bring supporting declarations into the file.

    **Empty** when the request specifies `names` or `indices`. The response returns the selected declarations, skips unselected theorem proofs, and includes a `tool_messages` warning. Fields such as `type` and the immediate dependencies still describe the selected declarations. Omit both selectors to get self-contained `content`.

    Also empty when the request sets `elaborate_proofs=false`.

??? "`tokens` · list[str] · Raw tokens from the declaration"
    The declaration's source code split into tokens.

??? "`signature` · str · Declaration signature (everything before the body)"
    The declaration signature, e.g., `theorem foo (x : Nat) : x = x` or `def bar : Nat`.

??? "`type` · str · Pretty-printed type of the declaration"
    Lean's pretty-printed type with annotations for non-default numeral types.

??? "`type_hash` · int | None · Hash of the canonical type expression"
    Hash of the type expression with term and universe binders compared by position. Renaming a bound variable preserves its hash. For comparisons with earlier Engine builds, re-extract polymorphic declarations to use the same universe naming convention.

??? "`unfolded_type_hash` · int | None · Hash after unfolding local elaboration auxiliaries"
    Hash of the type after unfolding module-local elaboration auxiliaries; useful for deduplication.

??? "`type_depth` · int · Structural depth of the type expression"
    The nesting depth of the declaration's type as a Lean expression. This field maxes out at 255.

??? "`term_depth` · int · Structural depth of the value expression"
    The nesting depth of the declaration's value or proof as a Lean expression, or 0 when the declaration has no value. This field maxes out at 255.

    Always `0` for theorems when `elaborate_proofs=false` — do not use it in that mode.

??? "`is_sorry` · bool · Whether the declaration contains a sorry"
    True if the declaration contains a `sorry`.

    Always `false` for theorems when `elaborate_proofs=false` — do not use it in that mode.

??? "`index` · int · 0-based index in original file"
    Zero-based position of the enclosing command. Several declarations can share one index, including declarations emitted by a macro or written in a `mutual` block. Use a document key in `names` to select a specific declaration.

??? "`line_pos` · int · 1-based line number where declaration starts"
    Line number where the declaration begins.

??? "`end_line_pos` · int · 1-based line number where declaration ends"
    Line number where the declaration ends.

??? "`proof_length` · int · Approximate number of tactics in proof"
    Rough measure of proof complexity based on tactic count. Only meaningful for theorems/lemmas with tactic proofs.

??? "`tactic_counts` · dict[str, int] · Map of tactic names to occurrence counts"
    Breakdown of which tactics are used and how often. Only meaningful for theorems/lemmas with tactic proofs.

??? "`wall_ms` · int · Wall-clock milliseconds to elaborate the command"
    How long this command took to elaborate. This field reports wall-clock time, so it can vary from run to run.

    Incomplete for theorems when `elaborate_proofs=false` — use with caution.

??? "`heartbeats` · int · Heartbeats consumed elaborating the command"
    Lean heartbeats consumed while elaborating this command.

    Incomplete for theorems when `elaborate_proofs=false` — use with caution.

??? "`local_type_dependencies` · list[str] · Local dependencies of the type"
    Local declarations that the declaration's type depends on (non-transitive).

??? "`local_value_dependencies` · list[str] · Local dependencies of the body"
    Local declarations that the declaration's body/proof depends on (non-transitive).

    Empty for theorems when `elaborate_proofs=false` — do not use it in that mode.

??? "`external_type_dependencies` · list[str] · Immediate external dependencies of the type"
    External constants (builtins, imports) that appear in the type.

??? "`external_value_dependencies` · list[str] · Immediate external dependencies of the body"
    External constants (builtins, imports) that appear in the body/proof.

    Empty for theorems when `elaborate_proofs=false` — do not use it in that mode.

??? "`local_syntactic_dependencies` · list[str] · Local constants explicitly written in source"
    Local constants referenced by identifiers written in the source. With elaboration enabled, Lean's resolution distinguishes global names from parameters and local variables. If a tactic resolves one identifier to different constants in separate goals, each resolved constant is included.

    Incomplete for theorems when `elaborate_proofs=false` — use with caution.

??? "`external_syntactic_dependencies` · list[str] · External constants explicitly written in source"
    External constants referenced by identifiers written in the source. With elaboration enabled, Lean's resolution distinguishes global names from parameters and local variables. If a tactic resolves one identifier to different constants in separate goals, each resolved constant is included.

    Incomplete for theorems when `elaborate_proofs=false` — use with caution.

??? "`declaration_messages` · dict · Messages specific to this declaration"
    Lean messages (`errors`, `warnings`, `infos`) specific to this declaration in the original document.

    Incomplete for theorems when `elaborate_proofs=false` — use with caution.

??? "`theorem_messages` · dict · (Deprecated) Messages specific to this declaration"
    Lean messages (`errors`, `warnings`, `infos`) specific to this declaration. For `extract_theorems`, this contains the same data as `declaration_messages`. For `extract_decls`, this is always empty.

    !!! warning "Deprecated"
        This field is deprecated. Use `declaration_messages` instead for new code.

## Python API

Install `axiom-axle` and set the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway).

```python
import asyncio
import os
from axle import AxleClient

async def main():
    url = os.environ["AXLE_API_URL"]
    async with AxleClient(url=url) as client:
        result = await client.extract_theorems(
            content=(
                'import Mathlib\n'
                'theorem foo : 1 = 1 := rfl'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.extract_theorems(
        content="import Mathlib\ntheorem foo : 1 = 1 := rfl\ntheorem bar : 2 = 2 := rfl",
        environment="lean-4.35.0",
        ignore_imports=True,  # Optional
        timeout_seconds=120,   # Optional
    )

    print(result.content)  # The processed Lean code
    for name, doc in result.documents.items():
        print(f"{name}: {doc.signature}")
        print(f"  Dependencies: {doc.local_value_dependencies}")
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Extract to default directory
axle extract-theorems combined.lean --environment lean-4.35.0
# Extract to custom directory
axle extract-theorems combined.lean -o my_theorems/ --environment lean-4.35.0
# Force overwrite
axle extract-theorems combined.lean -o my_theorems/ -f --environment lean-4.35.0
# Pipeline usage
cat combined.lean | axle extract-theorems - -o output/ --environment lean-4.35.0
```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
