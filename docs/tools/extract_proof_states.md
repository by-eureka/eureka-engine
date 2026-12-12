# extract_proof_states

Extract the tactic proof state at the end of each line of the given Lean code, as shown in a Lean editor's goal panel. A line can report several goals when a tactic runs on multiple branches. Trailing whitespace and comments can carry the last tactic's state. A final newline creates an empty line where the outer proof may still have goals. Lines with no tactic proof state are omitted.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/extract_proof_states" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem foo (n : Nat) : n + 0 = n := by\n  induction n with\n  | zero => rfl\n  | succ k ih => simp", "environment": "lean-4.35.0"}' | jq
```

## Example Response

Look at `proof_states` for line 2 to see the goal `n + 0 = n`. Lines 4 and 5 each report `no goals` after the corresponding induction case closes.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem foo (n : Nat) : n + 0 = n := by\n  induction n with\n  | zero => rfl\n  | succ k ih => simp",
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      },
      "proof_states": [
        {
          "line": 2,
          "proof_state": "n : ℕ\n⊢ n + 0 = n"
        },
        {
          "line": 3,
          "proof_state": "n : ℕ\n⊢ n + 0 = n"
        },
        {
          "line": 4,
          "proof_state": "no goals"
        },
        {
          "line": 5,
          "proof_state": "no goals"
        }
      ],
      "tool_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      },
      "truncated": false
    }
    ```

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

??? "`ignore_imports` · bool · default: `True` · Ignore import mismatches"
    Controls import statement handling:

    - `true` (default): Ignore the imports in `content` and substitute the environment's default header. This uses the pre-built cached environment, so it is fast. The substituted code is returned in the `content` field.
    - `false`: Process the imports in `content` exactly as written. This is significantly slower (the cached environment cannot be reused) and may produce inconsistent or incorrect results if a required dependency such as `Mathlib.Tactic` is missing. A warning is returned in these cases. See the troubleshooting page for more details.

??? "`environment` · str · required · Lean environment or version"
    Choose the environment whose compiler and libraries match the project. Use the exact ID returned by `GET /v1/environments` on the gateway that will run the proof.

??? "`timeout_seconds` · number · default: `120` · Max execution time in seconds"
    Worker execution budget in seconds. Queueing can extend the total wait. The gateway defaults to 120 seconds and caps ordinary requests at 900 seconds unless the operator configures different limits.

## Output Fields

??? "`proof_states` · list · Per-line proof states"
    List of `{line, proof_state}` objects, one per line that has a tactic proof state, in file order. `line` is the 1-based line number in `content`. `proof_state` is the pretty-printed goal state at the end of that line. Comment and blank lines can share the same pending goal and report its text at different line numbers. After a nested proof closes, nearby blank and comment lines can show the enclosing goal. The worker uses the tactic spans produced by its Lean version's incremental elaborator.

    The combined proof-state text, including repeated states, is capped at 10,000,000 characters. When the cap is reached, proof states for the remaining lines are omitted, `truncated` is set to `true`, and a warning is added to `tool_messages`.

??? "`truncated` · bool · True if proof states were omitted due to the size cap"
    Returns `true` if `proof_states` hit the 10,000,000-character cap and states for the remaining lines were omitted. A warning in `tool_messages` reports the line where truncation occurred.

??? "`content` · string · Processed Lean code"
    The Lean code used to look up proof states. Engine preserves LF and CRLF line endings, including a final newline when present. With `ignore_imports=true`, Engine may substitute the header.

??? "`source_map` · dict · optional · Body coordinates after import substitution"
    Present when the default header replaced the input header. The same Lean body starts at `input` in the request and at `content` in the processed result. Each position has a 1-based `line` and a 0-based `column` counted in Unicode characters. Positions before the body in the processed header cannot be mapped to the input.

??? "`lean_messages` · dict · Messages from Lean compiler"
    Messages from the Lean compiler with `errors`, `warnings`, and `infos` lists.
    Errors here indicate invalid Lean code (syntax errors, type errors, etc.); an empty `errors` list means the code compiles.

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`tool_messages` · dict · Messages from extract_proof_states tool"
    Messages from the extract_proof_states tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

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
        result = await client.extract_proof_states(
            content=(
                'import Mathlib\n'
                'theorem foo (n : Nat) : n + 0 = n := by\n'
                '  induction n with\n'
                '  | zero => rfl\n'
                '  | succ k ih => simp'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.extract_proof_states(
        content="import Mathlib\ntheorem foo (n : Nat) : n + 0 = n := by\n  induction n with\n  | zero => rfl\n  | succ k ih => simp",
        environment="lean-4.35.0",
        ignore_imports=True,  # Optional
        timeout_seconds=120,   # Optional
    )

    for state in result.proof_states:
        print(f"line {state.line}:\n{state.proof_state}")
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Basic usage
axle extract-proof-states proof.lean --environment lean-4.35.0
# Pipeline usage
cat proof.lean | axle extract-proof-states - --environment lean-4.35.0
```

## Related guides

- [Find the failing line in a proof](../guides/debug-a-proof.md)
- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
