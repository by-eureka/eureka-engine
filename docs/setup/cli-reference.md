# CLI Reference

Install `axiom-axle` in a Python environment and [choose your gateway](configuration.md#choose-your-gateway). Run `axle environments` to check which versions it serves.

```
axle [--url URL] [--json] COMMAND [ARGS]
```

Set `AXLE_API_KEY` to a credential issued for that gateway. Tool commands require `--environment` (for example `--environment lean-4.33.0`). Most take a
file or `-` for stdin and many support `-o/--output`:

```bash
axle check file.lean --environment lean-4.33.0
cat file.lean | axle check - --environment lean-4.33.0
axle theorem2sorry solution.lean -o problem.lean --environment lean-4.33.0
axle verify-proof statement.lean proof.lean --strict --environment lean-4.33.0
axle environments
```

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
