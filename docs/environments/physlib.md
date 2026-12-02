# Physlib

Choose Physlib for physics proofs that use Physlib or QuantumInfo.

## Environment

| Setting | Value |
| --- | --- |
| Environment ID | `physlib` |
| Lean toolchain | `leanprover/lean4:v4.34.1` |
| Library source | [9b22984adeb0ed3d15e8ccc9cd5aea2c790b5687](https://github.com/leanprover-community/physlib/tree/9b22984adeb0ed3d15e8ccc9cd5aea2c790b5687) |
| Mathlib in the pinned image | [d13f23b723b8a846827a245b89c10fc7d3f11612](https://github.com/leanprover-community/mathlib4/tree/d13f23b723b8a846827a245b89c10fc7d3f11612) |

Explore [the classical harmonic oscillator](https://github.com/leanprover-community/physlib/blob/9b22984adeb0ed3d15e8ccc9cd5aea2c790b5687/Physlib/ClassicalMechanics/HarmonicOscillator/Basic.lean) in the library revision used by this environment.

## Check a proof

Save this as `Proof.lean` for the Docker or CLI example. The imports match the worker's preloaded header.

```lean
import Mathlib
import Physlib
import QuantumInfo

theorem eureka_add_zero (n : Nat) : n + 0 = n := by simp
```

With a [hosted API key](../setup/configuration.md#authentication), send the same proof as JSON:

```bash
curl --fail-with-body -sS https://by-eureka.org/api/v1/check \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
  -d '{"environment":"physlib","content":"import Mathlib\nimport Physlib\nimport QuantumInfo\n\ntheorem eureka_add_zero (n : Nat) : n + 0 = n := by simp"}'
```

The response should have `okay: true`, an empty `failed_declarations` list, and `info.environment` set to `physlib`.

## Pull the worker

Sign in with a Docker Hub account that can pull `debganguly/eureka-engine`. This pinned release contains linux/amd64.

```bash
IMAGE=debganguly/eureka-engine@sha256:fdddf5434bd30f3b5a1588f14af95dc87c20af547c60725dae39485c75a1d6d9
docker pull --platform linux/amd64 "$IMAGE"
jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |
  docker run --rm -i --network none --pull never --platform linux/amd64 "$IMAGE"
```

After the ready event, look for `result.okay` in the reply to `local-1`. [Worker protocol and Mac instructions](../setup/docker.md)

## Related guides

- [Choose another environment](index.md)
- [Verify a candidate against a statement](../guides/verify-a-proof.md)
- [Lean 4.34.1 with Mathlib](lean-4.34.1.md) uses the same compiler.
