# check

Evaluate Lean code and collect all messages (errors, warnings, and info). Use this to check if code compiles without verification against a formal statement, or to get the output of `#check` / `#eval` statements.

> **Looking to confirm a proof?** `check` reports compilation only — its `okay` field stays `true` even when a declaration uses `sorry` or a disallowed axiom. If you want a single pass/fail for "is this a complete, valid proof of a given statement," use [`verify_proof`](verify_proof.md) instead, which folds those failures into `okay`.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\n#eval 2+2", "environment": "lean-4.35.0"}' | jq
```

## Example Response

Lean evaluates `2+2` on line 2 and reports `4` in `lean_messages.infos`. The file compiles, so `okay` is true.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\n#eval 2+2\n",
      "failed_declarations": [],
      "lean_messages": {
        "errors": [],
        "infos": [
          "-:2:0-2:5: info: 4\n"
        ],
        "warnings": []
      },
      "okay": true,
      "tool_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      }
    }
    ```

## See Also

For interactive compilation feedback without an API, try the [Lean 4 Web Playground](https://live.lean-lang.org).

## Input Parameters

??? "`content` · str · required · Lean source code"
    The Lean source code to be processed by this tool.

??? "`mathlib_options` · bool · default: `False` · Enable Mathlib options"
    If true, enables conventional Mathlib options. This toggle sets `linter.mathlibStandardSet` to true, `autoImplicit` to false, `relaxedAutoImplicit` to false, and `pp.unicode.fun` to true. It also runs the `#lint` environment linters and reports their findings in `lean_messages`.

??? "`run_env_linters` · bool · default: `False` · Run environment linters"
    If true, runs the `#lint` environment linters (such as `docBlame`, `simpNF` and `unusedArguments`) on the file's declarations and reports their findings in `lean_messages`. It changes no Lean options. `mathlib_options` also runs them.

??? "`global_options` · dict · Lean option overrides"
    A dictionary of Lean options (JSON format), applied to everything the request parses and elaborates, on top of the defaults and the `mathlib_options` preset. For example, `{"maxHeartbeats": 400000}` raises the elaboration heartbeats budget.

    Each name must be a registered Lean option, and its value must match the type the option was declared with: a boolean, an integer, or a string.

    For pretty-printer overrides on the tools that pretty-print output, see `delab_options`.

??? "`names` · list · Theorem names to process"
    Optional list of theorem names to process. If not specified, all theorems are processed.
    Performs a best-effort name resolution (e.g. `bar` resolves to `Foo.bar`) when no declaration
    matches the given name. When multiple declarations match, returns an error message listing the candidates.
    This includes named declarations emitted by Lean command macros.
    When `theorems_only` is `false`, these select over all declarations (not just theorems). Use the name returned by `extract_decls` to select an anonymous instance.

??? "`indices` · list · Theorem indices to process"
    Optional list of theorem indices to process (0-based). Supports negative indices:
    `-1` is the last theorem, `-2` is second-to-last, etc.
    Declarations emitted by command macros count at the point of expansion, in the order Lean elaborates them.
    If not specified, all theorems are processed.
    When `theorems_only` is `false`, these select over all declarations (not just theorems).

??? "`theorems_only` · bool · default: `True` · Process theorems/lemmas only"
    If `true` (default), only `theorem`/`lemma` declarations are processed. Set to `false` to process all declaration kinds (`def`/`instance`/`abbrev`/`opaque`/etc). When `false`, `names` and `indices` select over all declarations rather than just theorems.

??? "`ignore_imports` · bool · default: `True` · Ignore import mismatches"
    Controls import statement handling:

    - `true` (default): Ignore the imports in `content` and substitute the environment's default header. This uses the pre-built cached environment, so it is fast. The substituted code is returned in the `content` field.
    - `false`: Process the imports in `content` exactly as written. This is significantly slower (the cached environment cannot be reused) and may produce inconsistent or incorrect results if a required dependency such as `Mathlib.Tactic` is missing. A warning is returned in these cases. See the troubleshooting page for more details.

??? "`environment` · str · required · Lean environment or version"
    Choose the environment whose compiler and libraries match the project. Use the exact ID returned by `GET /v1/environments` on the gateway that will run the proof.

??? "`timeout_seconds` · number · default: `120` · Max execution time in seconds"
    Worker execution budget in seconds. Queueing can extend the total wait. The gateway defaults to 120 seconds and caps ordinary requests at 900 seconds unless the operator configures different limits.

## Output Fields

??? "`okay` · bool · True if the Lean code compiles"
    Returns `true` if the code compiles without errors. Warnings don't affect this value. An error in a selected proof also makes `okay` false when the tool skips another member of its `mutual` block.

    This only reflects compilation. It does **not** mean the code is a complete, valid proof: a declaration that uses `sorry`, disallowed axioms, or unsafe definitions still compiles and leaves `okay` as `true`. Those findings are reported in `tool_messages.warnings` (with the offending names in `failed_declarations`). If you need to know whether the input is a real proof, also check that `failed_declarations` is empty, or better yet, use [`verify_proof`](verify_proof.md).

??? "`content` · string · Processed Lean code"
    The Lean code that was actually processed. May differ from input if `ignore_imports=true` caused header injection.

??? "`source_map` · dict · optional · Body coordinates after import substitution"
    Present when the default header replaced the input header. The same Lean body starts at `input` in the request and at `content` in the processed result. Each position has a 1-based `line` and a 0-based `column` counted in Unicode characters. Positions before the body in the processed header cannot be mapped to the input.

??? "`lean_messages` · dict · Messages from Lean compiler"
    Messages from the Lean compiler with `errors`, `warnings`, and `infos` lists.
    Errors here indicate invalid Lean code (syntax errors, type errors, etc.); an empty `errors` list means the code compiles.

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`tool_messages` · dict · Messages from check tool"
    Messages from the check tool with `errors`, `warnings`, and `infos` lists.

    When a tactic runs on several goals at the same source location, `infos` reports the distinct goal states together. When a proof ends with open goals, the diagnostic reports the goals that remain at the end of the proof.

    Validation findings — uses of `sorry`, disallowed axioms, or unsafe definitions — are reported as warnings here. Use [`verify_proof`](verify_proof.md) to treat them as errors.

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`failed_declarations` · list · Declaration names that failed validation"
    List of declaration names that have compilation or validation errors. A full-file check includes named declarations emitted by command macros. These are declarations that do not compile, use `sorry`, use disallowed axioms, etc. A name that conflicts with an imported or earlier declaration is reported here. Use the location in `lean_messages.errors` to find the rejected declaration. A file-level validation finding (e.g. use of `open private`) marks every declaration in the file as failed.

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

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
        result = await client.check(
            content=(
                'import Mathlib\n'
                '#eval 2+2'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.check(
        content="import Mathlib\n#eval 2+2",
        environment="lean-4.35.0",
        mathlib_options=False,     # Optional
        ignore_imports=True,     # Optional
        timeout_seconds=120,      # Optional
    )

    print(result.okay)  # True if code compiles
    print(result.okay and not result.failed_declarations)  # True if code compiles AND contains only complete, valid proofs
    print(result.content)  # The processed Lean code
    print(result.lean_messages.infos)  # ["4\n"]
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Basic usage
axle check theorem.lean --environment lean-4.35.0
# Pipeline usage
cat theorem.lean | axle check - --environment lean-4.35.0
# Exit non-zero if code is invalid
axle check theorem.lean --strict --environment lean-4.35.0
# Use in shell conditionals
if axle check theorem.lean --strict --environment lean-4.35.0 > /dev/null; then
    echo "Valid Lean code"
fi
```

## Related guides

- [Find the failing line in a proof](../guides/debug-a-proof.md)
- [Verify a candidate against a statement](../guides/verify-a-proof.md)
- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
