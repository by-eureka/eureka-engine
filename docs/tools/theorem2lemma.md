# theorem2lemma

Convert between `theorem` and `lemma` declaration keywords.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
# Convert all to lemmas
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/theorem2lemma" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo : 1 = 1 := rfl\ntheorem bar : 2 = 2 := rfl", "environment": "lean-4.28.0"}' | jq
```

??? "Another request"
    ```bash
    # Convert specific theorems by index to theorems
    curl --fail-with-body -sS "$AXLE_API_URL/api/v1/theorem2lemma" \
      -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
        -d '{"content": "import Mathlib\nlemma foo : 1 = 1 := rfl\nlemma bar : 2 = 2 := rfl", "environment": "lean-4.28.0", "indices": [0], "target": "theorem"}' | jq
    ```

## Example Response

In `content`, both declarations now begin with `lemma`. Their names, statements and `rfl` proofs are preserved.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\nlemma foo : 1 = 1 := rfl\nlemma bar : 2 = 2 := rfl\n",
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

??? "`target` · str · default: `lemma` · Target keyword (lemma or theorem)"
    The keyword to convert to. Use `lemma` or `theorem`. Defaults to `lemma`.

??? "`theorems_only` · bool · default: `True` · Process theorems/lemmas only"
    If `true` (default), only `theorem`/`lemma` declarations are processed. Set to `false` to process all declaration kinds (`def`/`instance`/`abbrev`/`opaque`/etc). When `false`, `names` and `indices` select over all declarations rather than just theorems.

    Note: on this tool, operations on non-theorem kinds are a no-op.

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

??? "`tool_messages` · dict · Messages from theorem2lemma tool"
    Messages from the theorem2lemma tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`content` · string · Lean code with updated declaration keywords"
    The code with `theorem` converted to `lemma` (or vice versa) for the specified declarations.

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
        result = await client.theorem2lemma(
            content=(
                'import Mathlib\n'
                'theorem foo : 1 = 1 := rfl\n'
                'theorem bar : 2 = 2 := rfl'
            ),
            environment='lean-4.28.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    # Convert all theorems to lemmas
    result = await axle.theorem2lemma(content=lean_code, environment="lean-4.28.0")

    # Convert specific theorems by name
    result = await axle.theorem2lemma(
        content=lean_code,
        environment="lean-4.28.0",
        names=["foo", "bar"],
    )

    # Convert by index
    result = await axle.theorem2lemma(
        content=lean_code,
        environment="lean-4.28.0",
        indices=[0, -1],  # first and last
    )

    # Convert to theorem instead
    result = await axle.theorem2lemma(
        content=lean_code,
        environment="lean-4.28.0",
        target="theorem",
    )
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Convert all theorems to lemmas
axle theorem2lemma theorems.lean --environment lean-4.28.0
# Convert specific theorems by name
axle theorem2lemma theorems.lean --names foo,bar --environment lean-4.28.0
# Convert to theorem instead
axle theorem2lemma lemmas.lean --target theorem --environment lean-4.28.0
# Convert first and last theorems
axle theorem2lemma theorems.lean --indices 0,-1 --environment lean-4.28.0
# Pipeline usage
cat theorems.lean | axle theorem2lemma - --environment lean-4.28.0 | axle check - --environment lean-4.28.0
```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
