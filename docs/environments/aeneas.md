# Aeneas

Use this environment to check Lean proofs for Rust programs translated by Aeneas.

## Environment

| Setting | Value |
| --- | --- |
| Environment ID | `aeneas` |
| Lean toolchain | `leanprover/lean4:v4.35.0` |
| Library source | [fc321a28317f458338ce01fe684927eae0fa8f9e](https://github.com/AeneasVerif/aeneas/tree/fc321a28317f458338ce01fe684927eae0fa8f9e) |
| Lake project | [backends/lean](https://github.com/AeneasVerif/aeneas/tree/fc321a28317f458338ce01fe684927eae0fa8f9e/backends/lean) |
| Mathlib in the pinned image | [56a005855ea17e0b0958f73ec801ae140b0a1679](https://github.com/leanprover-community/mathlib4/tree/56a005855ea17e0b0958f73ec801ae140b0a1679) |

Explore [the eight-bit byte used in translated programs](https://github.com/AeneasVerif/aeneas/blob/fc321a28317f458338ce01fe684927eae0fa8f9e/backends/lean/Aeneas/Data/Byte.lean) in the library revision used by this environment.

## Check a proof

An Aeneas byte holds eight bits. Converting 256 to a byte wraps to zero. Lean can decide this equality by computing the byte's value.

Save this as `Proof.lean`. The imports match the worker's preloaded header.

```lean
import Mathlib
import Aeneas

theorem eureka_byte_wrap : Byte.val (Byte.ofNat 256) = 0 := by
  decide
```

With the [AXLE CLI configured](../setup/cli-reference.md), check the file:

```bash
axle check Proof.lean --environment aeneas
```

With the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway) set, send the same proof as JSON.

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
  -d '{"environment":"aeneas","content":"import Mathlib\nimport Aeneas\n\ntheorem eureka_byte_wrap : Byte.val (Byte.ofNat 256) = 0 := by\n  decide"}'
```

The response should have `okay: true`, an empty `failed_declarations` list, and `info.environment` set to `aeneas`.

## Pull the worker

Sign in with a Docker Hub account that can pull `debganguly/eureka-engine`. This pinned release supports linux/amd64.

With an empty cache, the compressed layers total 2.9 GiB (`linux/amd64`). [Download and disk usage](../setup/docker.md#plan-for-the-download).

```bash
IMAGE=debganguly/eureka-engine@sha256:557b3258620ca17b89579f0cda3decfdd2e86e584fb5eab5b81557142972f3c7
docker pull --platform linux/amd64 "$IMAGE"
jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |
  docker run --rm -i --network none --pull never --platform linux/amd64 "$IMAGE"
```

After the ready event, look for `result.okay` in the reply to `local-1`. [Worker protocol and Mac instructions](../setup/docker.md)

## Related guides

- [Choose another environment](index.md)
- [Verify a candidate against a statement](../guides/verify-a-proof.md)
- [Lean 4.35.0 with Mathlib](lean-4.35.0.md) uses the same compiler.
- [CSLib](cslib.md) uses the same compiler.
