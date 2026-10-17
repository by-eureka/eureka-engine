# Quick Start

## Check Lean code

The simplest operation is checking whether Lean code compiles.

### HTTP API

```bash
curl -s -X POST https://by-eureka.org/api/v1/check \
    -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem citation_needed : 1 + 1 = 2 := by decide", "environment": "lean-4.33.0"}' | jq
```

Add `-H "Authorization: Bearer $EUREKA_API_KEY"` to use an API key (higher concurrency; see
[Configuration](configuration.md#authentication)).

### Python

```python
import asyncio
from axle import AxleClient  # pip install axiom-axle

async def main():
    async with AxleClient(url="https://by-eureka.org") as client:
        result = await client.check(
            content="import Mathlib\ntheorem citation_needed : 1 + 1 = 2 := by decide",
            environment="lean-4.33.0",
        )
        # okay means it compiled; failed_declarations catches sorry, disallowed axioms, etc.
        print(f"Compiles: {result.okay}")
        print(f"Valid proof: {result.okay and not result.failed_declarations}")
        print("Errors:", result.lean_messages.errors)

asyncio.run(main())
```

### CLI

```bash
export AXLE_API_URL=https://by-eureka.org
axle check mytheorem.lean --environment lean-4.33.0
echo "def meaning_of_life := 42\n#print meaning_of_life" | axle check - --environment lean-4.33.0
```

## Verify a proof against a statement

```bash
curl -s -X POST https://by-eureka.org/api/v1/verify_proof \
    -H "Content-Type: application/json" \
    -d '{"formal_statement": "import Mathlib\ntheorem add_comm_example (a b : Nat) : a + b = b + a := by sorry",
         "content": "import Mathlib\ntheorem add_comm_example (a b : Nat) : a + b = b + a := Nat.add_comm a b",
         "environment": "lean-4.33.0"}' | jq .okay
```

Set `"use_comparator": true` to have Lean FRO's Comparator judge the proof as well
(see the [verify_proof](../tools/verify_proof.md) page).

## MCP

The `axiom-axle-mcp` package wraps the API as a Model Context Protocol server; point it at this
deployment with `AXLE_API_URL=https://by-eureka.org`.

## Next Steps

- [Configuration](configuration.md): environments, authentication, limits
- [Python API](python-api.md), [CLI Reference](cli-reference.md)
