# CLI Reference

The `axle` CLI (from `pip install axiom-axle`) works against this deployment:

```
export AXLE_API_URL=https://by-eureka.org
axle [--url URL] [--json] COMMAND [ARGS]
```

Set `AXLE_API_KEY` as described in [authentication](configuration.md#authentication). Tool commands require `--environment` (for example `--environment lean-4.33.0`). Most take a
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

Exit codes: 0 success, 1 failure, 2 output file exists (use `-f`), 3 validation failed with `--strict`.

Choose the matching [environment](../environments/index.md), or try the [proof verification walkthrough](../guides/verify-a-proof.md).
