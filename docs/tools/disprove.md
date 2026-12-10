# disprove

Attempt to disprove theorems by proving their negations. Named theorems emitted by a command macro are included in elaboration order. Use the public names reported by `check` to select those theorems.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/disprove" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem solid_fact : 1 = 1 := rfl\ntheorem bold_claim : 2 = 3 := rfl", "environment": "lean-4.35.0"}' | jq
```

## Example Response

Plausible reports a counterexample for `bold_claim`. The outcome for `solid_fact` is `inconclusive`.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem solid_fact : 1 = 1 := rfl\ntheorem bold_claim : 2 = 3 := rfl\n",
      "disproved_theorems": [
        "bold_claim"
      ],
      "lean_messages": {
        "errors": [
          "-:3:30-3:33: error: Type mismatch\n  rfl\nhas type\n  ?m.8 = ?m.8\nbut is expected to have type\n  2 = 3\n",
          "-:3:8-3:18: error: Not a definitional equality: the left-hand side\n  2\nis not definitionally equal to the right-hand side\n  3\n"
        ],
        "infos": [],
        "warnings": []
      },
      "negated": {
        "bold_claim": "¬2 = 3",
        "solid_fact": "¬1 = 1"
      },
      "results": {
        "bold_claim": "Disprove: Plausible reported a counterexample.\n\n===================\nFound a counter-example!\nissue: 2 = 3 does not hold\n(0 shrinks)\n-------------------",
        "solid_fact": "Disprove: failed to prove negation."
      },
      "tool_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      },
      "disproof_outcomes": {
        "bold_claim": "counterexample",
        "solid_fact": "inconclusive"
      }
    }
    ```

## See Also

This tool is partially powered by [Plausible](https://github.com/leanprover-community/plausible), a Lean 4 library for property-based testing and counterexample generation.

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

??? "`terminal_tactics` · list · default: `['grind']` · Tactics to try when attempting to disprove"
    Tactics tried in order to prove the negation. Each candidate can be a single tactic or a sequence separated by newlines or semicolons. `grind` often works for false statements. Defaults to 'grind'. A tactic can refer to the selected theorem's universe parameters and enclosing universe declarations, even when those names do not appear in the goal type.
    If an attempt in the final environment is unsuccessful, the tool also tries the theorem's declaration scope. This makes local notation, open namespaces and local instances available.
    A terminal tactic must produce a complete proof that Lean's kernel accepts. The proof and its negated statement may use only Lean's standard axioms. The tool continues to the next tactic if this check fails.

??? "`theorems_only` · bool · default: `True` · Process theorems/lemmas only"
    If `true` (default), only `theorem`/`lemma` declarations are processed. Set to `false` to process all declaration kinds (`def`/`instance`/`abbrev`/`opaque`/etc). When `false`, `names` and `indices` select over all declarations rather than just theorems.

    Note: on this tool, operations on non-theorem kinds are a no-op.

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

??? "`tool_messages` · dict · Messages from disprove tool"
    Messages from the disprove tool with `errors`, `warnings`, and `infos` lists.
    Errors here indicate tool-specific issues (not Lean compilation errors).

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`results` · dict · Map from theorem name to disprove result"
    Each theorem maps to a string indicating the outcome of the disprove attempt. A theorem Lean rejects because its name is already in use is skipped. Look in `lean_messages.errors` for the diagnostic.

??? "`disproof_outcomes` · dict · Evidence for each disproof attempt"
    `negation_proved` means a terminal tactic proved the negation. `counterexample` means Plausible reported a witness. `inconclusive` means neither method produced a result, including when Plausible could not generate samples and no tactic proved the negation.

??? "`negated` · dict · Map from theorem name to negated goal"
    Each theorem maps to the negated goal type that was attempted. The printed goal uses notation available to a reader importing the source. Overloaded numerals retain their types, and instance arguments are shown when Lean cannot infer the same instance.

??? "`disproved_theorems` · list · List of theorem names with a proof or a counterexample report"
    This list includes names with `negation_proved` and `counterexample` outcomes. Use `disproof_outcomes` when you need to distinguish them.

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
        result = await client.disprove(
            content=(
                'import Mathlib\n'
                'theorem solid_fact : 1 = 1 := rfl\n'
                'theorem bold_claim : 2 = 3 := rfl'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.disprove(
        content=lean_code,
        environment="lean-4.35.0",
        names=["conjecture1", "conjecture2"],  # Optional
        ignore_imports=True,                   # Optional
    )
    print(result.disproved_theorems)  # ["conjecture2"]
    print(result.results)  # Per-theorem results
    print(result.negated)  # Per-theorem negated goals
    print(result.content)  # The processed Lean code
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Disprove all theorems
axle disprove theorems.lean --environment lean-4.35.0
# Disprove specific theorems by name
axle disprove theorems.lean --names main_theorem,helper --environment lean-4.35.0
# Disprove specific theorems by index
axle disprove theorems.lean --indices 0,-1 --environment lean-4.35.0
# Pipeline usage
cat theorems.lean | axle disprove - --environment lean-4.35.0
```

## Related guides

- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
