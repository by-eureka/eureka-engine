# CSLib

Use CSLib for proofs that import its computer-science library.

## Environment

| Setting | Value |
| --- | --- |
| Environment ID | `cslib` |
| Lean toolchain | `leanprover/lean4:v4.35.0` |
| Library source | [5b56df99362532c46e1175381fbbdd755bd56030](https://github.com/leanprover/cslib/tree/5b56df99362532c46e1175381fbbdd755bd56030) |
| Mathlib in the pinned image | [56a005855ea17e0b0958f73ec801ae140b0a1679](https://github.com/leanprover-community/mathlib4/tree/56a005855ea17e0b0958f73ec801ae140b0a1679) |

Explore [deterministic automata and their runs](https://github.com/leanprover/cslib/blob/5b56df99362532c46e1175381fbbdd755bd56030/Cslib/Computability/Automata/DA/Basic.lean) in the library revision used by this environment.

## Check a proof

After one input symbol, a deterministic automaton is in the state reached by its first transition. The proof unfolds one step of the run and uses its initial state.

Save this as `Proof.lean`. The imports match the worker's preloaded header.

```lean
import Mathlib
import Cslib

theorem eureka_first_step (machine : Cslib.Automata.DA Bool Bool)
    (input : Cslib.ωSequence Bool) :
    machine.run input 1 = machine.tr machine.start (input 0) := by
  change machine.run input (0 + 1) = _
  rw [Cslib.Automata.DA.run_succ, Cslib.Automata.DA.run_zero]
```

With the [AXLE CLI configured](../setup/cli-reference.md), check the file:

```bash
axle check Proof.lean --environment cslib
```

With the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway) set, send the same proof as JSON.

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
  -d '{"environment":"cslib","content":"import Mathlib\nimport Cslib\n\ntheorem eureka_first_step (machine : Cslib.Automata.DA Bool Bool)\n    (input : Cslib.ωSequence Bool) :\n    machine.run input 1 = machine.tr machine.start (input 0) := by\n  change machine.run input (0 + 1) = _\n  rw [Cslib.Automata.DA.run_succ, Cslib.Automata.DA.run_zero]"}'
```

The response should have `okay: true`, an empty `failed_declarations` list, and `info.environment` set to `cslib`.

## Pull the worker

Sign in with a Docker Hub account that can pull `debganguly/eureka-engine`. This pinned release supports linux/amd64.

With an empty cache, the compressed layers total 2.9 GiB (`linux/amd64`). [Download and disk usage](../setup/docker.md#plan-for-the-download).

```bash
IMAGE=debganguly/eureka-engine@sha256:534e00fd8925440699a6ebcf3ddcd2608f9ffe697aef2940bf32379f8cd105a2
docker pull --platform linux/amd64 "$IMAGE"
jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |
  docker run --rm -i --network none --pull never --platform linux/amd64 "$IMAGE"
```

After the ready event, look for `result.okay` in the reply to `local-1`. [Worker protocol and Mac instructions](../setup/docker.md)

## Related guides

- [Choose another environment](index.md)
- [Verify a candidate against a statement](../guides/verify-a-proof.md)
- [Lean 4.35.0 with Mathlib](lean-4.35.0.md) uses the same compiler.
- [Aeneas](aeneas.md) uses the same compiler.
