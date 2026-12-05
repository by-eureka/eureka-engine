# CLI Reference

Install `axiom-axle` in a Python environment and [choose your gateway](configuration.md#choose-your-gateway). Use a hosted API key or the credential issued for your own deployment. Run `axle environments` to see which workers it serves.

## Check a file

Save the [quickstart theorem](quickstart.md#try-it-in-the-workbench) as `Proof.lean`. From the same directory, check it on Lean 4.35.0 and print the two fields that tell you whether Lean compiled the file and found an incomplete declaration. The output filter uses jq.

```bash
axle --json check Proof.lean --environment lean-4.35.0 |
  jq '{okay, failed_declarations}'
```

```json
{"okay":true,"failed_declarations":[]}
```

## Make a practice problem and verify its solution

Use the same file to create a statement with its proof replaced by `sorry`. Pick a fresh output filename for the exercise. Then verify the original solution against that statement.

```bash
axle theorem2sorry Proof.lean --environment lean-4.35.0 -o Statement.lean
axle verify-proof Statement.lean Proof.lean --environment lean-4.35.0 --strict
```

The first command writes `theorem eureka_add_zero (n : Nat) : n + 0 = n := sorry` in `Statement.lean`. The second exits 0 for the original proof. Verify `Statement.lean` against itself to see the placeholder rejected with exit code 3. For grading independently supplied candidates, keep a trusted copy of the original statement. [Verify a proof in CI](../guides/verify-in-ci.md)

## Command syntax

```text
axle [--url URL] [--json] COMMAND [ARGS]
```

Tool commands take an environment ID. Most accept a filename or `-` for stdin, and many accept `-o/--output`. To pipe Lean source into the checker, run `axle check - --environment lean-4.35.0 < Proof.lean`.

List parameters are comma-separated (`--names foo,bar`), dict parameters `key=value` pairs or
JSON (`--declarations foo=bar` or `--declarations-file mapping.json`), and boolean flags that
default to true are disabled with `--no-` (`--no-use-def-eq`).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The command completed. With `--strict` on `verify-proof`, the candidate passed verification. |
| 1 | The client reported an error, such as a rejected credential or invalid tool arguments. |
| 2 | A multi-file export would overwrite existing output, or the CLI could not parse its arguments. |
| 3 | The tool returned `okay: false` and `--strict` was set. |

`check --strict` follows the compilation verdict. A theorem containing `sorry` can compile and exit 0. To require a solution to the original statement, use [verify-proof in CI](../guides/verify-in-ci.md).

Choose the matching [environment](../environments/index.md), or try the [proof verification walkthrough](../guides/verify-a-proof.md).
