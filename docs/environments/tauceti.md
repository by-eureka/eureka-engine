# TauCeti

Use this environment for proofs that import the TauCeti library alongside Mathlib.

## Environment

| Setting | Value |
| --- | --- |
| Environment ID | `tauceti` |
| Lean toolchain | `leanprover/lean4:v4.36.0-rc1` |
| Library source | [469cd8e08a918e133b260bcad0b60b8a1daf591a](https://github.com/TauCetiProject/TauCeti/tree/469cd8e08a918e133b260bcad0b60b8a1daf591a) |
| Mathlib in the pinned image | [e3e75e86143b43849829fdcd44a39a6b0fe35234](https://github.com/leanprover-community/mathlib4/tree/e3e75e86143b43849829fdcd44a39a6b0fe35234) |

Explore [integrality and torsion in the circle group](https://github.com/TauCetiProject/TauCeti/blob/469cd8e08a918e133b260bcad0b60b8a1daf591a/TauCeti/Algebra/AddCircle.lean) in the library revision used by this environment.

The generated umbrella omits modules whose declarations collide with Mathlib, along with modules that import them. To see the exact names for this deployment:

```bash
curl -fsS "$AXLE_API_URL/v1/environments" | jq '.[] | select(.name == "tauceti") | .excluded_modules'
```

## Check a proof

On the rational circle, taking two half-turns returns to zero. TauCeti reduces the group equation to rational arithmetic, which `norm_num` discharges.

Save this as `Proof.lean`. The imports match the worker's preloaded header.

```lean
import Mathlib
import TauCeti

theorem eureka_two_half_turns : (2 : ℤ) • ((1 / 2 : ℚ) : AddCircle (1 : ℚ)) = 0 := by
  apply AddCircle.zsmul_coe_eq_zero (c := 1)
  norm_num
```

With the [AXLE CLI configured](../setup/cli-reference.md), check the file:

```bash
axle check Proof.lean --environment tauceti
```

With the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway) set, send the same proof as JSON.

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
  -d '{"environment":"tauceti","content":"import Mathlib\nimport TauCeti\n\ntheorem eureka_two_half_turns : (2 : ℤ) • ((1 / 2 : ℚ) : AddCircle (1 : ℚ)) = 0 := by\n  apply AddCircle.zsmul_coe_eq_zero (c := 1)\n  norm_num"}'
```

The response should have `okay: true`, an empty `failed_declarations` list, and `info.environment` set to `tauceti`.

## Pull the worker

Sign in with a Docker Hub account that can pull `debganguly/eureka-engine`. This pinned release supports linux/amd64.

With an empty cache, the compressed layers total 6.2 GiB (`linux/amd64`). [Download and disk usage](../setup/docker.md#plan-for-the-download).

```bash
IMAGE=debganguly/eureka-engine@sha256:fd294fddaeaab49c6fa4266918f697c7d684d87b8e69412c024ed0b32e27672c
docker pull --platform linux/amd64 "$IMAGE"
jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |
  docker run --rm -i --network none --pull never --platform linux/amd64 "$IMAGE"
```

After the ready event, look for `result.okay` in the reply to `local-1`. [Worker protocol and Mac instructions](../setup/docker.md)

## Related guides

- [Choose another environment](index.md)
- [Verify a candidate against a statement](../guides/verify-a-proof.md)
