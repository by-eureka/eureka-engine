# Lean 4.33.1 with Mathlib

Use this environment for projects built with Lean 4.33.1 and the Mathlib revision below.

## Environment

| Setting | Value |
| --- | --- |
| Environment ID | `lean-4.33.1` |
| Lean toolchain | `leanprover/lean4:v4.33.1` |
| Catalog Mathlib revision | [v4.33.1](https://github.com/leanprover-community/mathlib4/tree/v4.33.1) |
| Mathlib in the pinned image | [0df444a360eaa60ab8c11dca51a86af692955474](https://github.com/leanprover-community/mathlib4/tree/0df444a360eaa60ab8c11dca51a86af692955474) |

## Check a proof

Save this as `Proof.lean`. The imports match the worker's preloaded header.

```lean
import Mathlib

theorem eureka_add_zero (n : Nat) : n + 0 = n := by simp
```

With the [AXLE CLI configured](../setup/cli-reference.md), check the file:

```bash
axle check Proof.lean --environment lean-4.33.1
```

With the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway) set, send the same proof as JSON.

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
  -d '{"environment":"lean-4.33.1","content":"import Mathlib\n\ntheorem eureka_add_zero (n : Nat) : n + 0 = n := by simp"}'
```

The response should have `okay: true`, an empty `failed_declarations` list, and `info.environment` set to `lean-4.33.1`.

## Pull the worker

Sign in with a Docker Hub account that can pull `debganguly/eureka-engine`. This pinned release supports linux/amd64.

With an empty cache, the compressed layers total 2.7 GiB (`linux/amd64`). [Download and disk usage](../setup/docker.md#plan-for-the-download).

```bash
IMAGE=debganguly/eureka-engine@sha256:be0dc1c5a45194744e39052784bef98a2cf634fb1bcee3e0d41ab4da7953833a
docker pull --platform linux/amd64 "$IMAGE"
jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |
  docker run --rm -i --network none --pull never --platform linux/amd64 "$IMAGE"
```

After the ready event, look for `result.okay` in the reply to `local-1`. [Worker protocol and Mac instructions](../setup/docker.md)

## Related guides

- [Choose another environment](index.md)
- [Verify a candidate against a statement](../guides/verify-a-proof.md)
