# PrimeGapsLib

Choose PrimeGapsLib for results in the PrimeGaps namespace. Its compiler is a release candidate.

## Environment

| Setting | Value |
| --- | --- |
| Environment ID | `primegapslib` |
| Lean toolchain | `leanprover/lean4:v4.33.0-rc1` |
| Library source | [1faa7b14e82ddebc2772dfb9153922f01b106477](https://github.com/AxiomMath/PrimeGapsLib/tree/1faa7b14e82ddebc2772dfb9153922f01b106477) |
| Mathlib in the pinned image | [288f16d9a07189233a9bc5e1c143c38d1f3f4d37](https://github.com/leanprover-community/mathlib4/tree/288f16d9a07189233a9bc5e1c143c38d1f3f4d37) |

Explore [the prime-gap bound conditional on Bombieri–Vinogradov](https://github.com/AxiomMath/PrimeGapsLib/blob/1faa7b14e82ddebc2772dfb9153922f01b106477/PrimeGaps/Bounded246.lean) in the library revision used by this environment.

## Check a proof

Assuming Bombieri–Vinogradov, the library gives a pair of primes at distance at most 246 beyond any threshold. Apply the result at 100. The hypothesis stays explicit in the theorem.

Save this as `Proof.lean`. The imports match the worker's preloaded header.

```lean
import Mathlib
import PrimeGaps

theorem eureka_prime_pair_after_100 (hBV : BombieriVinogradov) :
    ∃ p q : ℕ, 100 ≤ p ∧ p < q ∧ p.Prime ∧ q.Prime ∧ q ≤ p + 246 := by
  exact bombieriVinogradov_implies_prime_gap_le_246 hBV 100
```

With the [AXLE CLI configured](../setup/cli-reference.md), check the file:

```bash
axle check Proof.lean --environment primegapslib
```

With the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway) set, send the same proof as JSON.

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
  -d '{"environment":"primegapslib","content":"import Mathlib\nimport PrimeGaps\n\ntheorem eureka_prime_pair_after_100 (hBV : BombieriVinogradov) :\n    ∃ p q : ℕ, 100 ≤ p ∧ p < q ∧ p.Prime ∧ q.Prime ∧ q ≤ p + 246 := by\n  exact bombieriVinogradov_implies_prime_gap_le_246 hBV 100"}'
```

The response should have `okay: true`, an empty `failed_declarations` list, and `info.environment` set to `primegapslib`.

## Pull the worker

Sign in with a Docker Hub account that can pull `debganguly/eureka-engine`. This pinned release supports linux/amd64.

With an empty cache, the compressed layers total 2.8 GiB (`linux/amd64`). [Download and disk usage](../setup/docker.md#plan-for-the-download).

```bash
IMAGE=debganguly/eureka-engine@sha256:cac41e48671a4f19fef333925baf8b7e05d9cacf8c41afb219e2dac0422de4d9
docker pull --platform linux/amd64 "$IMAGE"
jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |
  docker run --rm -i --network none --pull never --platform linux/amd64 "$IMAGE"
```

After the ready event, look for `result.okay` in the reply to `local-1`. [Worker protocol and Mac instructions](../setup/docker.md)

## Related guides

- [Choose another environment](index.md)
- [Verify a candidate against a statement](../guides/verify-a-proof.md)
