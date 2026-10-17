# Tool Troubleshooting

## Reading Error Messages

### Fatal errors

When a request fails entirely, the response has an error at the top level:

| Error | Meaning | Action |
|-------|---------|--------|
| `user_error` | Invalid request (missing parameters, bad arguments, unknown environment or name) | Fix the request |
| `internal_error` | A bug in the engine | Report it |
| `error` | Runtime failure after the internal retries (worker crash) | Rarely worth retrying |
| `error` + `error_type: LeanResourceExceeded` | The worker hit its memory cap (16 GB) | Reduce the problem |
| `error` + `error_type: LeanTimeout` | The worker exceeded its time budget | Simplify the input or raise `timeout_seconds` |

### Non-fatal messages

Responses carry two message fields, each with `errors`, `warnings` and `infos`:

| Field | Contents |
|-------|----------|
| `lean_messages` | Output from Lean itself, as `-:line:col-line:col: severity: text`; an empty `errors` list means the code compiles |
| `tool_messages` | The tool's own findings: verification failures, failed repairs, goals at sorries and errors, notes |

## Interpreting the `okay` field

For every tool, `okay` is `true` exactly when `lean_messages.errors` is empty and
`tool_messages.errors` is empty. What counts as a tool error differs:

- **`check`**: compilation only. A declaration that uses `sorry`, a disallowed axiom or
  unsafe code is reported as a `tool_messages` warning and in `failed_declarations`; it
  does not move `okay`. For a pass/fail on a real proof, require `okay and not failed_declarations`,
  or use `verify_proof`.
- **`verify_proof`**: compilation plus strict verification: a missing declaration, a changed
  statement, a sorry, a disallowed axiom or unsafe code sets `okay: false`. With
  `use_comparator`, a Comparator rejection does too.
- **`repair_proofs`**: compilation plus no failed repairs.

## Import mismatches

Each environment has a default header (its `imports`, usually `import Mathlib`) that is
already loaded in the workers. With `ignore_imports=true` (the default) the imports in your
code are replaced by it, a note is added to `tool_messages.infos`, and the substituted code is
returned in `content`. With `ignore_imports=false` your imports are processed as written: much
slower, and missing modules produce errors.

## Unsupported constructs

The tools are designed around files of imports, definitions and theorems that compile. Files
with parse errors, unknown identifiers outside proofs, `open … in` chains, `section`s and
heavy macros may be transformed imperfectly. Use `normalize` first, and prefer code that
compiles: if the input compiles, the output should compile.

## Slow Lean execution

1. Use the default header (it is cached).
2. Set `reparse=false` on transformation tools when you do not need fresh Lean messages.
3. Use `names` / `indices` to skip the proofs of other declarations.
4. On `verify_proof`, `permitted_sorries` skips the proofs of trusted helpers.
5. On `extract_decls`, `elaborate_proofs=false`, `dependencies_only=true` or `elaborate=false` trade completeness for speed.
