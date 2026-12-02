# Choose an environment

Match the compiler in your project's `lean-toolchain` file, then match its library and Mathlib revision. For an existing Lake project, the Mathlib commit is the `rev` of the `mathlib` package in `lake-manifest.json`. A release candidate such as `4.33.0-rc1` has its own toolchain.

Each page gives you the import header, an HTTP example and a pinned Docker worker where a release is recorded. You can check the [live hosted environments](https://by-eureka.org/v1/environments) without signing in.

## Lean with Mathlib

| Environment | Lean compiler | Import header |
| --- | --- | --- |
| [Lean 4.35.0 with Mathlib](lean-4.35.0.md) | `4.35.0` | `import Mathlib` |
| [Lean 4.34.1 with Mathlib](lean-4.34.1.md) | `4.34.1` | `import Mathlib` |
| [Lean 4.33.1 with Mathlib](lean-4.33.1.md) | `4.33.1` | `import Mathlib` |
| [Lean 4.33.0 with Mathlib](lean-4.33.0.md) | `4.33.0` | `import Mathlib` |
| [Lean 4.32.2 with Mathlib](lean-4.32.2.md) | `4.32.2` | `import Mathlib` |
| [Lean 4.31.0 with Mathlib](lean-4.31.0.md) | `4.31.0` | `import Mathlib` |
| [Lean 4.30.0 with Mathlib](lean-4.30.0.md) | `4.30.0` | `import Mathlib` |
| [Lean 4.29.0 with Mathlib](lean-4.29.0.md) | `4.29.0` | `import Mathlib` |
| [Lean 4.28.0 with Mathlib](lean-4.28.0.md) | `4.28.0` | `import Mathlib` |
| [Lean 4.27.0 with Mathlib](lean-4.27.0.md) | `4.27.0` | `import Mathlib` |
| [Lean 4.26.0 with Mathlib](lean-4.26.0.md) | `4.26.0` | `import Mathlib` |
| [Lean 4.25.1 with Mathlib](lean-4.25.1.md) | `4.25.1` | `import Mathlib` |
| [Lean 4.24.0 with Mathlib](lean-4.24.0.md) | `4.24.0` | `import Mathlib` |
| [Lean 4.23.0 with Mathlib](lean-4.23.0.md) | `4.23.0` | `import Mathlib` |
| [Lean 4.22.0 with Mathlib](lean-4.22.0.md) | `4.22.0` | `import Mathlib` |
| [Lean 4.21.0 with Mathlib](lean-4.21.0.md) | `4.21.0` | `import Mathlib` |

## Specialist libraries

| Environment | Lean compiler | Import header |
| --- | --- | --- |
| [CSLib](cslib.md) | `4.35.0` | `import Mathlib` · `import Cslib` |
| [Physlib](physlib.md) | `4.34.1` | `import Mathlib` · `import Physlib` · `import QuantumInfo` |
| [PrimeGapsLib](primegapslib.md) | `4.33.0-rc1` | `import Mathlib` · `import PrimeGaps` |
| [Aeneas](aeneas.md) | `4.35.0` | `import Mathlib` · `import Aeneas` |
| [TauCeti](tauceti.md) | `4.36.0-rc1` | `import Mathlib` · `import TauCeti` |

## Start a proof

Use the [quickstart](../setup/quickstart.md) for the hosted service or [run a worker offline](../setup/docker.md). The [tool reference](../tools/index.md) applies across these environments.
