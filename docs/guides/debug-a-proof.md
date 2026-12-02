# Find the failing line in a proof

Suppose you have evidence for `P ∧ Q` and want to prove `Q ∧ P`. Both facts are in the hypothesis `h`. The order matters. This example uses [Lean 4.35.0 with Mathlib](../environments/lean-4.35.0.md).

## Reproduce the type mismatch

Paste the following into the [workbench](https://by-eureka.org/app/) and choose **Check**. If you prefer the terminal, save it as `Swap.lean` and use the command below. The first bullet contains the mistake.

```lean
import Mathlib

theorem swapPair (P Q : Prop) (h : P ∧ Q) : Q ∧ P := by
  constructor
  · exact h.1
  · exact h.1
```

With the [CLI configured](../setup/cli-reference.md), print the first Lean error.

```bash
axle --json check Swap.lean --environment lean-4.35.0 |
  jq -r '.lean_messages.errors[0]'
```

Lean points to line 5. It prints `h.left` for `h.1` and says that it has type `P` where `Q` was expected. The compiler already knows what you need to provide.

## Inspect the goal at the cursor

In the workbench, choose **Goals** and put the cursor on line 5. From the CLI, ask for the same line's proof state.

```bash
axle --json extract-proof-states Swap.lean --environment lean-4.35.0 |
  jq -r '.proof_states[] | select(.line == 5) | .proof_state'
```

```text
case left
P Q : Prop
h : P ∧ Q
⊢ Q
```

The lines above `⊢` are your hypotheses. The expression after it is the goal. Here `constructor` split the target into two goals, first `Q` and then `P`. The first goal needs the second part of `h`.

## Fix and recheck

Replace **only the first** `exact h.1` with `exact h.2`. Leave the second bullet as `exact h.1` and choose **Check** again. From the terminal:

```bash
axle --json check Swap.lean --environment lean-4.35.0 |
  jq '{okay, failed_declarations, errors: .lean_messages.errors}'
```

```json
{"okay":true,"failed_declarations":[],"errors":[]}
```

Putting `sorry` on line 5 instead would leave `swapPair` in `failed_declarations`. To require a complete solution to a fixed problem, [verify the candidate against the original statement](verify-a-proof.md). For the shape of a goals response and its line numbers, see [extract_proof_states](../tools/extract_proof_states.md).
