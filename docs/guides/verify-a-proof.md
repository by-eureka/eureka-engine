# Verify a proof against a statement

A candidate can compile after changing the theorem it was supposed to prove. Use `verify_proof` when the statement is fixed and the proof comes from another author, a solver, or a model. Keep your original statement as the reference.

## Give Engine both files

Save the problem as `Statement.lean`:

```lean
import Mathlib

theorem eureka_add_zero (n : Nat) : n + 0 = n := by sorry
```

Copy it to `Candidate.lean` and replace `by sorry` with `by simp`. In the same directory, send both files. Use the key from the [quickstart](../setup/quickstart.md#send-the-same-proof-over-http).

```bash
jq -n --rawfile statement Statement.lean --rawfile proof Candidate.lean \
  '{environment:"lean-4.35.0", formal_statement:$statement, content:$proof}' |
  curl --fail-with-body -sS https://by-eureka.org/api/v1/verify_proof \
    -H "Authorization: Bearer $AXLE_API_KEY" -H 'Content-Type: application/json' --data-binary @-
```

## Read the verdict

For this example, `okay` is true. Try replacing `n + 0 = n` with `0 = 0` in the candidate only. The candidate still compiles with `by simp`, but verification rejects the changed statement. Read `tool_messages.errors` for verification findings and `lean_messages.errors` for compiler diagnostics.

To run these two files on every push or on an offline runner, follow [Verify a proof in CI](verify-in-ci.md). For a type error, [inspect the goal at the failing line](debug-a-proof.md#inspect-the-goal-at-the-cursor). The [verify_proof reference](../tools/verify_proof.md) covers permitted placeholders, declaration matching, and the optional Comparator.
