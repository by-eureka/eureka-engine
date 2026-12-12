# rename

Rename declarations and their references in Lean code. Rename can edit a declaration name written as an argument to a command macro. Declarations that share an argument require the same edit at that position. Uses of qualified export aliases follow the renamed declaration and keep any field projections. Rename updates explicit `open` member and hiding lists. An `open … renaming …` clause keeps its chosen aliases when a declaration moves into another namespace. Names that match keywords or notation at the edit site are quoted. Hygienic term and tactic quotations retain their local bindings when captured declarations are renamed.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/rename" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo : 1 = 1 := rfl\ntheorem baz : 1 = 1 := foo", "declarations": {"foo": "bar"}, "environment": "lean-4.35.0"}' | jq
```

## Example Response

Read `content` to see both changes. The declaration is now named `bar`, and the proof of `baz` uses the new name.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem bar : 1 = 1 := rfl\ntheorem baz : 1 = 1 := bar\n",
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

??? "`declarations` · dict · required · Map from old declaration names to new names"
    A dictionary mapping original declaration names to their new names (JSON format).
    All references to renamed declarations are updated throughout the code. Moving a declaration updates its export to the destination namespace and retains other members under their original export.

    CLI supports `key=val,key=val` format or `--declarations-file mapping.json`.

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

??? "`tool_messages` · dict · Messages from rename tool"
    Messages from the rename tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`content` · string · Lean code with renamed declarations"
    The Lean code with renamed declarations. The transformed code with all specified declarations renamed. References are updated throughout.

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
        result = await client.rename(
            content=(
                'import Mathlib\n'
                'theorem foo : 1 = 1 := rfl\n'
                'theorem baz : 1 = 1 := foo'
            ),
            declarations={'foo': 'bar'},
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.rename(
        content="import Mathlib\ntheorem foo : 1 = 1 := rfl\ntheorem baz : 1 = 1 := foo",
        declarations={"foo": "bar"},
        environment="lean-4.35.0",
        timeout_seconds=120,  # Optional
    )
    print(result.content)  # theorem bar : 1 = 1 := rfl
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Rename using command-line mapping
axle rename theorem.lean --declarations foo=bar,helper=main_helper --environment lean-4.35.0
# Rename using JSON file
axle rename theorem.lean --declarations-file mapping.json --environment lean-4.35.0
# Save to file
axle rename theorem.lean --declarations foo=bar -o renamed.lean --environment lean-4.35.0
# Pipeline usage
cat theorem.lean | axle rename - --declarations foo=bar --environment lean-4.35.0 | axle check - --environment lean-4.35.0
```

## Examples

??? "Basic rename with reference updates"
    Renaming `original` → `renamed` also updates all references:

    **Before:**
    ```lean
    theorem original : 1 + 1 = 2 := by simp
    example : 2 = 1 + 1 := original.symm
    ```

    **After:**
    ```lean
    theorem renamed : 1 + 1 = 2 := by simp
    example : 2 = 1 + 1 := renamed.symm
    ```

??? "Namespaced declarations"
    Use fully qualified names (`ns.original`) to rename declarations inside namespaces:

    **Before:**
    ```lean
    namespace ns
    theorem original : 1 + 1 = 2 := by simp
    example : 2 = 1 + 1 := original.symm
    end ns

    example : 2 = 1 + 1 := ns.original.symm
    ```

    **After** (with `{"ns.original": "ns.renamed"}`):
    ```lean
    namespace ns
    theorem renamed : 1 + 1 = 2 := by simp
    example : 2 = 1 + 1 := renamed.symm
    end ns

    example : 2 = 1 + 1 := ns.renamed.symm
    ```

??? "Renaming inductive types"
    Renaming an inductive type also updates constructor references:

    **Before:**
    ```lean
    inductive enum
    | caseA
    | caseB

    example : enum := enum.caseA
    ```

    **After** (with `{"enum": "caseEnum"}`):
    ```lean
    inductive caseEnum
    | caseA
    | caseB

    example : caseEnum := caseEnum.caseA
    ```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
