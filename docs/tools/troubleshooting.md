# Read a tool result

When a tool processes a file, it returns diagnostics alongside its output. For HTTP failures or a top-level `user_error`, `internal_error` or `error`, use [Troubleshoot a request](../setup/troubleshooting.md).

## Reading error messages

`lean_messages.errors` contains compiler diagnostics. Each message can include a line and column followed by Lean's explanation. `tool_messages.errors` contains findings from the requested operation, such as a candidate whose statement differs from the reference. Both message objects also have `warnings` and `infos` lists.

Look at `content` in the response when matching a diagnostic to a line. Engine may have substituted the environment's import header before processing the file. [See a real type error and its goal](../guides/debug-a-proof.md)

## Interpreting the `okay` field

| Tool | How to read the result |
| --- | --- |
| [check](check.md) | `okay` reports compilation. For a whole-file check with the default selection, also inspect `failed_declarations` for incomplete or disallowed declarations. |
| [verify_proof](verify_proof.md) | `okay` is the verdict against the supplied formal statement under the requested verification options. Read `tool_messages.errors` when the candidate compiles but is rejected. |
| [repair_proofs](repair_proofs.md) | `okay` reports whether the repaired file compiles and the requested repairs succeeded. Verify the returned candidate against the original statement before accepting it as a solution. |

For the other tools, read their documented output fields. For example, [extract_proof_states](extract_proof_states.md) returns `proof_states` and `truncated`. A proof can still have a type error even when Engine can show the goals on other lines. [Walk through a failing tactic](../guides/debug-a-proof.md#inspect-the-goal-at-the-cursor)

### Why a successful check can list `failed_declarations`

Lean accepts `sorry` as a placeholder. When the [quickstart theorem](../setup/quickstart.md#see-what-an-unfinished-proof-looks-like) contains one, `check` returns `okay: true` and `failed_declarations: ["eureka_add_zero"]`. Read `tool_messages.warnings` for the reason Engine flagged each name. Restore the proof and run the same check again to see the list empty.

## Import mismatches

Compare your `lean-toolchain` and Mathlib revision with the [environment guide](../environments/index.md). With the default `ignore_imports=true`, Engine uses that environment's preloaded header. Look at the returned `content` and `tool_messages.infos` to see a substitution. To check the written imports on tools that support it, set `ignore_imports=false`. Every imported module must be present in the worker.

## Slow Lean execution

To investigate one declaration, use `names` or `indices` on a tool that supports selection. Its diagnostics then cover the selected work. Use the full file again for the final check. On transformation tools, `reparse=false` skips the second elaboration when you only need the edited source. Consult the tool's input list before using either option.

For CI that requires a proof of a fixed statement, keep the reference and candidate as separate inputs. [Verify a proof in CI](../guides/verify-in-ci.md)
