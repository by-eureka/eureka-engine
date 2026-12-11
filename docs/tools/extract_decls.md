# extract_decls

Split a file containing one or more declarations into smaller units, each containing a single declaration along with any required dependencies. This is the replacement for the deprecated [`extract_theorems`](extract_theorems.md) tool, and works for all declaration kinds (def, theorem, lemma, abbrev, instance, structure, etc.). The returned source keeps custom commands that leave scoped notation active, run an attribute or export command, register a declaration alias, or change a rule directly in the default simp set or an imported named simp set. It includes declarations targeted by those commands.

To build a dependency graph over a file without paying for the pretty-printed types, hashes, and self-contained declaration sources, two inputs trade completeness for speed. `dependencies_only=true` computes only each declaration's kind, position, and dependency lists. `elaborate=false` skips elaboration entirely and reports only the constants named in the source text.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/extract_decls" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ndef foo : Nat := 1\ntheorem bar : foo = 1 := rfl", "environment": "lean-4.35.0"}' | jq
```

## Example Response

There are two entries in `documents`. The entry for `bar` lists `foo` in `local_type_dependencies` because its statement refers to `foo`. Read `documents.bar.content` for a Lean file containing both declarations.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ndef foo : Nat := 1\ntheorem bar : foo = 1 := rfl\n",
      "documents": {
        "bar": {
          "content": "import Mathlib\n\ndef foo : Nat := 1\n\ntheorem bar : foo = 1 := rfl",
          "declaration": "theorem bar : foo = 1 := rfl",
          "declaration_messages": {
            "errors": [],
            "infos": [],
            "warnings": []
          },
          "end_line_pos": 3,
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
            "Nat"
          ],
          "index": 1,
          "is_sorry": false,
          "kind": "theorem",
          "line_pos": 3,
          "local_syntactic_dependencies": [
            "foo"
          ],
          "local_type_dependencies": [
            "foo"
          ],
          "local_value_dependencies": [
            "foo"
          ],
          "proof_length": 0,
          "signature": "theorem bar : foo = 1",
          "tactic_counts": {},
          "term_depth": 2,
          "theorem_messages": {
            "errors": [],
            "infos": [],
            "warnings": []
          },
          "tokens": [
            "theorem",
            "bar",
            ":",
            "foo",
            "=",
            "1",
            ":=",
            "rfl"
          ],
          "type": "foo = 1",
          "type_depth": 4,
          "type_hash": 254164366,
          "unfolded_type_hash": 254164366
        },
        "foo": {
          "content": "import Mathlib\n\ndef foo : Nat := 1",
          "declaration": "def foo : Nat := 1",
          "declaration_messages": {
            "errors": [],
            "infos": [],
            "warnings": []
          },
          "end_line_pos": 2,
          "external_syntactic_dependencies": [
            "Nat"
          ],
          "external_type_dependencies": [
            "Nat"
          ],
          "external_value_dependencies": [
            "OfNat.ofNat",
            "Nat",
            "instOfNatNat"
          ],
          "index": 0,
          "is_sorry": false,
          "kind": "def",
          "line_pos": 2,
          "local_syntactic_dependencies": [],
          "local_type_dependencies": [],
          "local_value_dependencies": [],
          "proof_length": 0,
          "signature": "def foo : Nat",
          "tactic_counts": {},
          "term_depth": 3,
          "theorem_messages": {
            "errors": [],
            "infos": [],
            "warnings": []
          },
          "tokens": [
            "def",
            "foo",
            ":",
            "Nat",
            ":=",
            "1"
          ],
          "type": "ℕ",
          "type_depth": 0,
          "type_hash": 421340980,
          "unfolded_type_hash": 421340980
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

??? "`names` · list · Declaration names to extract"
    Optional list of declaration names. Use a key from the response's `documents` field, including Lean's generated name for an anonymous instance. The tool looks for an exact match first, then tries qualified names ending in the requested name. An ambiguous name returns the matching candidates. Omit both `names` and `indices` to extract every declaration.

??? "`indices` · list · Declaration indices to extract"
    Optional list of zero-based declaration indices in source order. Negative indices count from the end of the file, with `-1` selecting the last declaration. If you also supply `names`, the tool returns the union of both selections.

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

??? "`elaborate_proofs` · bool · default: `True` · Elaborate theorem proofs"
    If `true` (default), proofs are fully elaborated. Set to `false` to replace every theorem proof with `sorry` before elaboration (a large speedup on proof-heavy files). Statement-level fields and all fields of non-theorem declarations are unaffected.

    When `false`, emits a `tool_messages` warning and:

    - These fields are empty — do not use them: `content`; for theorems `is_sorry`, `term_depth`, `local_value_dependencies`, `external_value_dependencies`.
    - These fields are incomplete — use with caution: `lean_messages`, `declaration_messages`; for theorems `local_syntactic_dependencies`, `external_syntactic_dependencies`, `wall_ms`, `heartbeats`.

??? "`dependencies_only` · bool · default: `False` · Extract dependencies only"
    If `false` (default), every document field is computed. Set to `true` to compute only each declaration's `kind`, `index`, `line_pos`, `end_line_pos`, `is_sorry`, and the six dependency lists (`local`/`external` × `type`/`value`/`syntactic`). This skips the pretty-printed types, hashes, and self-contained declaration sources, which dominate the cost on files with many declarations. Use this to build a dependency graph over a file.

    When `true`, emits a `tool_messages` warning and these fields are empty and should not be used: `declaration`, `content`, `tokens`, `signature`, `type`, `type_hash`, `unfolded_type_hash`, `type_depth`, `term_depth`, `proof_length`, `tactic_counts`, `wall_ms`, `heartbeats`, `theorem_messages`, `declaration_messages`. `verbosity` and `delab_options` have no effect.

??? "`elaborate` · bool · default: `True` · Elaborate the file"
    If `true` (default), the file is elaborated. Set to `false` to skip elaboration entirely and report only the constants named in each declaration's source text, resolved against the environment's imports. Parse-only results cover written declarations. Elaboration also resolves constants introduced by tactics, notation, and macro expansion.

    When `false`, emits a `tool_messages` warning and populates only `kind`, `index`, `line_pos`, `end_line_pos`, `local_syntactic_dependencies`, and `external_syntactic_dependencies`; every other document field is empty. `lean_messages` holds only header and parse errors. `elaborate_proofs`, `dependencies_only`, `verbosity`, and `delab_options` have no effect.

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

    With `names` or `indices`, the response omits diagnostics from skipped proofs and proof diagnostics outside the final selection. Lean can still report errors in statements, definitions, and supporting commands.

??? "`tool_messages` · dict · Messages from extraction tool"
    Messages from the extraction tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    With `names` or `indices`, the response omits diagnostics from skipped proofs and proof diagnostics outside the final selection. Lean can still report errors in statements, definitions, and supporting commands.

??? "`documents` · dict · Declaration names mapped to self-contained documents"
    Dictionary mapping declaration names to self-contained Lean code documents. Each key is a declaration name, and the value is a self-contained breakdown of the declaration, including a content field containing that declaration plus all dependencies it needs (imports, definitions, etc.). The source includes declarations that introduce namespaces used by opens in commands, terms, and tactics. Declarations named by a term-local open list, hiding clause, or renaming clause are included even if the proof body never refers to them. The source also includes inferred instances used during elaboration, such as in a `guard_expr` tactic. The type and value dependency lists describe the elaborated declaration. If Lean rejects a declaration because its name is already in use, its document includes the source and diagnostic, an empty `type`, and null type hashes. For anonymous declarations, use the returned key in `names`. An anonymous instance can also be selected by `_instance_<line>_<column>`. Lines start at 1 and columns at 0 in the processed source. With elaboration, named declarations emitted by command macros appear under their resolved names. Generated names use their qualified spelling and a numbered suffix when needed. Their declaration and signature fields render the expanded declaration. Source positions and standalone content use the original macro invocation. Diagnostics shared by several declarations remain in lean_messages.

??? "`timings` · dict · Execution timing breakdown"
    Timing information in milliseconds for various stages of processing.

## Document Fields

Each document in the `documents` dictionary contains the fields below. Local dependencies on hygienic declarations generated by command macros use the same keys as `documents`.

!!! note "Field applicability"
    Not all fields are meaningful for all declaration kinds. For example, `proof_length` and `tactic_counts` are only relevant for theorems/lemmas with tactic proofs. For other declaration kinds (def, abbrev, structure, class, inductive, etc.), these fields may be empty or zero.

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
        result = await client.extract_decls(
            content=(
                'import Mathlib\n'
                'def foo : Nat := 1\n'
                'theorem bar : foo = 1 := rfl'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.extract_decls(
        content="import Mathlib\ndef foo : Nat := 1\ntheorem bar : foo = 1 := rfl",
        environment="lean-4.35.0",
        ignore_imports=True,  # Optional
        timeout_seconds=120,   # Optional
    )

    print(result.content)  # The processed Lean code
    for name, doc in result.documents.items():
        print(f"{name}: {doc.declaration}")
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Extract to default directory
axle extract-decls combined.lean --environment lean-4.35.0
# Extract to custom directory
axle extract-decls combined.lean -o my_decls/ --environment lean-4.35.0
# Force overwrite
axle extract-decls combined.lean -o my_decls/ -f --environment lean-4.35.0
# Pipeline usage
cat combined.lean | axle extract-decls - -o output/ --environment lean-4.35.0
```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
