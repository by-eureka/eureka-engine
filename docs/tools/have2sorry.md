# have2sorry

Replace proofs of `have` statements with `sorry`. Write out inferred result and binder types and fill placeholders in annotations before erasing the proof. The replacement preserves overloaded numeral types. If a shared tactic site needs different annotations in different branches, the binding stays in place and a warning explains why. In a generated declaration, only bindings written in the command macro invocation can be erased. A binding shared with an unselected declaration stays in place.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/have2sorry" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo : 1 = 1 ∧ 2 = 2 := by\n  have h1 : 1 = 1 := by rfl\n  have h2 : 2 = 2 := by rfl\n  exact ⟨h1, h2⟩", "environment": "lean-4.35.0"}' | jq
```

## Example Response

Read the two local `have` statements in `content`. Their proofs now use `sorry`, while the final `exact ⟨h1, h2⟩` still combines them.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem foo : 1 = 1 ∧ 2 = 2 := by\n  have h1 : 1 = 1 := sorry\n  have h2 : 2 = 2 := sorry\n  exact ⟨h1, h2⟩\n",
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": [
          "-:2:8-2:11: warning: declaration uses `sorry`\n"
        ]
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
    When `theorems_only` is `false`, these select over all declarations (not just theorems). Use the name returned by `extract_decls` to select an anonymous instance.

??? "`indices` · list · Theorem indices to process"
    Optional list of theorem indices to process (0-based). Supports negative indices:
    `-1` is the last theorem, `-2` is second-to-last, etc.
    If not specified, all theorems are processed.
    When `theorems_only` is `false`, these select over all declarations (not just theorems).

??? "`theorems_only` · bool · default: `True` · Process theorems/lemmas only"
    If `true` (default), only `theorem`/`lemma` declarations are processed. Set to `false` to process all declaration kinds (`def`/`instance`/`abbrev`/`opaque`/etc). When `false`, `names` and `indices` select over all declarations rather than just theorems.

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

??? "`tool_messages` · dict · Messages from have2sorry tool"
    Messages from the have2sorry tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`content` · string · Lean code with have proof bodies replaced by sorry"
    The `have` structure is preserved.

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
        result = await client.have2sorry(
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
    result = await axle.have2sorry(
        content=lean_code,
        environment="lean-4.35.0",
        names=["main_theorem"],  # Optional
    )
    print(result.content)
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Replace all have statements
axle have2sorry theorem.lean --environment lean-4.35.0
# Replace from specific theorems
axle have2sorry theorem.lean --names main_proof,helper --environment lean-4.35.0
# Pipeline usage
cat theorem.lean | axle have2sorry - --environment lean-4.35.0 | axle check - --environment lean-4.35.0
```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
