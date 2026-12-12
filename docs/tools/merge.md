# merge

Combine multiple Lean files into a single file. Merged duplicates retain their `simp` registrations in their source scopes. Explicit `simp` arguments and standalone `attribute [simp]` declarations keep their original rewrite statements when merging convertible theorems. Declarations emitted by one command macro invocation stay together. Matching invocations merge when one retains all completed proofs. Proof completeness is evaluated per declaration, including when one name prefixes another.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/merge" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"documents": ["import Mathlib\ntheorem foo : 1 = 1 := rfl", "import Mathlib\ntheorem bar : 2 = 2 := rfl"], "environment": "lean-4.35.0"}' | jq
```

## Example Response

The returned `content` has one `import Mathlib` header followed by the theorems `foo` and `bar`. Use that string when writing the merged file.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\n\ntheorem foo : 1 = 1 := rfl\n\ntheorem bar : 2 = 2 := rfl\n",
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

??? "`documents` · list[str] · required · List of Lean code strings to merge"
    Multiple Lean files to combine into a single file. Duplicate declarations are merged intelligently.

??? "`use_def_eq` · bool · default: `True` · Use definitional equality for deduplication"
    Merge matches each declaration's universe parameters by position. When a later proof completes a theorem, the exported theorem keeps its first signature, including its universe parameter names. When `true`, merge compares types and definition values using equality after kernel reduction. When `false`, it compares the expressions structurally.

    Defaults to true.

??? "`include_alts_as_comments` · bool · default: `False` · Preserve alternate versions as comments"
    When deduplicating, preserves all versions of a merged declaration as comments for reference. Alternate text containing Lean block-comment delimiters is retained as line comments. Defaults to false.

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
    Use the environment default for mismatched headers when `true` (default). With `false`, Lean checks each input with its own imports. The merged file includes the submitted directives in an order that respects each input. Strict inputs must agree on `module` and `prelude` and have compatible import order.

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

??? "`tool_messages` · dict · Messages from merge tool"
    Messages from the merge tool with `errors`, `warnings`, and `infos` lists. With `reparse=true`, `errors` also identifies clean declarations whose elaborated type or definition changes after combining strict imports. Read `warnings` for dependency cycles and `infos` for renames.

??? "`content` · string · All input files merged into a single Lean file"
    Duplicates and dependencies are resolved.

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
        result = await client.merge(
            documents=['import Mathlib\ntheorem foo : 1 = 1 := rfl',
                       'import Mathlib\ntheorem bar : 2 = 2 := rfl'],
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.merge(
        documents=[code1, code2, code3],
        environment="lean-4.35.0",
        use_def_eq=True,                  # Optional
        include_alts_as_comments=False,   # Optional
        timeout_seconds=120,              # Optional
    )
    print(result.content)
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Merge multiple files to stdout
axle merge theorem1.lean theorem2.lean theorem3.lean --environment lean-4.35.0
# Merge all .lean files in directory
axle merge *.lean -o combined.lean --environment lean-4.35.0
# Merge and check
axle merge *.lean --environment lean-4.35.0 | axle check - --environment lean-4.35.0
```

## Demo

### Merge two files in the same namespace

Both files define `Measures.value`. The first file uses 1.

```lean
namespace Measures
def value : Nat := 1
end Measures
```

The second file uses 2 and includes a theorem about its own definition.

```lean
namespace Measures
def value : Nat := 2
theorem second : value = 2 := rfl
end Measures
```

Pass the two strings in `documents`, in that order. The merge keeps `Measures.value`, renames the conflicting definition to `Measures.value_1`, and updates `Measures.second` to use it. If an input already uses that suffix, the merge chooses the next available name. Read `tool_messages.infos` for the actual renames.

### Use the merged module

Save the returned `content` as `Merged.lean` in your Lean project. A second file can import both definitions and the theorem.

```lean
import Merged

example : Measures.value = 1 := rfl
example : Measures.value_1 = 2 := Measures.second
```

### How the merge chooses and orders declarations

- **Equivalent declarations.** The merge compares theorem statements. For definitions it also compares their values. Set `use_def_eq=false` to require structural equality.
- **Alternate proofs.** The merge prefers a complete proof. Set `include_alts_as_comments=true` to keep the other proofs as comments. If all attempts are incomplete, the output includes the alternatives.
- **Scope and order.** Namespaces, section variables and open declarations stay with the code that uses them. Each mutual block stays together. A later proof can move ahead of a declaration or a `#check` that needs it. Scope-local commands such as notation and attributes can constrain this order.
- **Diagnostics.** With the default `reparse=true`, read `lean_messages.errors` to see whether Lean accepted the merged source. Read `tool_messages.warnings` for dependency cycles. To check for unfinished proofs, run `check` on the result and inspect `failed_declarations`.
- **Project imports.** Set `ignore_imports=false` to keep each input’s project imports. A strict merge returns a request error if the headers disagree on `module`, `prelude`, or relative import order. When the combined header changes a clean declaration, the default re-elaboration identifies it in `tool_messages.errors`. Check both message lists before using the merged file.

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
