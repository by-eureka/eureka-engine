# Choose an environment

Choose the Lean compiler your project uses, then compare its Mathlib commit and any specialist library. Each guide includes a proof, the imports it needs, and commands to run it locally or over HTTP.

## Match an existing project

Run these commands from the Lake project that imports Mathlib. The first prints the compiler toolchain. The second prints the resolved Mathlib commit from the lockfile.

```bash
cat lean-toolchain
jq -er '.packages[] | select(.name == "mathlib") | .rev' lake-manifest.json
```

Match the start of the commit to the Mathlib column below. Each link opens the full revision shipped in that worker. If you are working in the Mathlib repository itself, use `git rev-parse HEAD` for its checked-out revision. A release candidate such as `4.33.0-rc1` has its own compiler.

The download column shows the compressed image layers for an empty Docker cache. Docker can reuse layers you already have. [Plan for the download](../setup/docker.md#plan-for-the-download).

## Lean with Mathlib

| Environment | Lean compiler | Mathlib in image | Import header | Download |
| --- | --- | --- | --- | --- |
| [Lean 4.35.0 with Mathlib](lean-4.35.0.md) | `4.35.0` | [`56a005855ea1`](https://github.com/leanprover-community/mathlib4/tree/56a005855ea17e0b0958f73ec801ae140b0a1679) | `import Mathlib` | 2.8 GiB (`linux/amd64`) |
| [Lean 4.34.1 with Mathlib](lean-4.34.1.md) | `4.34.1` | [`d13f23b723b8`](https://github.com/leanprover-community/mathlib4/tree/d13f23b723b8a846827a245b89c10fc7d3f11612) | `import Mathlib` | 2.8 GiB (`linux/amd64`) |
| [Lean 4.33.1 with Mathlib](lean-4.33.1.md) | `4.33.1` | [`0df444a360ea`](https://github.com/leanprover-community/mathlib4/tree/0df444a360eaa60ab8c11dca51a86af692955474) | `import Mathlib` | 2.7 GiB (`linux/amd64`) |
| [Lean 4.33.0 with Mathlib](lean-4.33.0.md) | `4.33.0` | [`db584cd6d46c`](https://github.com/leanprover-community/mathlib4/tree/db584cd6d46c92f209a44c0f1c829460d327499d) | `import Mathlib` | 2.8 GiB (`linux/amd64`) |
| [Lean 4.32.2 with Mathlib](lean-4.32.2.md) | `4.32.2` | [`905b95818eb3`](https://github.com/leanprover-community/mathlib4/tree/905b95818eb32af7874a58b427f50c1711a5e96c) | `import Mathlib` | 2.7 GiB (`linux/amd64`) |
| [Lean 4.31.0 with Mathlib](lean-4.31.0.md) | `4.31.0` | [`fabf563a7c95`](https://github.com/leanprover-community/mathlib4/tree/fabf563a7c95a166b8d7b6efca11c8b4dc9d911f) | `import Mathlib` | 2.7 GiB (`linux/amd64`) |
| [Lean 4.30.0 with Mathlib](lean-4.30.0.md) | `4.30.0` | [`c5ea00351c28`](https://github.com/leanprover-community/mathlib4/tree/c5ea00351c28e24afc9f0f84379aa41082b1188f) | `import Mathlib` | 2.7 GiB (`linux/amd64`) |
| [Lean 4.29.0 with Mathlib](lean-4.29.0.md) | `4.29.0` | [`8a178386ffc0`](https://github.com/leanprover-community/mathlib4/tree/8a178386ffc0f5fef0b77738bb5449d50efeea95) | `import Mathlib` | 2.7 GiB (`linux/amd64`) |
| [Lean 4.28.0 with Mathlib](lean-4.28.0.md) | `4.28.0` | [`8f9d9cff6bd7`](https://github.com/leanprover-community/mathlib4/tree/8f9d9cff6bd728b17a24e163c9402775d9e6a365) | `import Mathlib` | 2.5 GiB (`linux/amd64`) |
| [Lean 4.27.0 with Mathlib](lean-4.27.0.md) | `4.27.0` | [`a3a10db0e9d6`](https://github.com/leanprover-community/mathlib4/tree/a3a10db0e9d66acbebf76c5e6a135066525ac900) | `import Mathlib` | 2.5 GiB (`linux/amd64`) |
| [Lean 4.26.0 with Mathlib](lean-4.26.0.md) | `4.26.0` | [`2df2f0150c27`](https://github.com/leanprover-community/mathlib4/tree/2df2f0150c275ad53cb3c90f7c98ec15a56a1a67) | `import Mathlib` | 2.5 GiB (`linux/amd64`) |
| [Lean 4.25.1 with Mathlib](lean-4.25.1.md) | `4.25.1` | [`77b45269e088`](https://github.com/leanprover-community/mathlib4/tree/77b45269e0888a839059d6678a32631c8066da21) | `import Mathlib` | 2.3 GiB (`linux/amd64`) |
| [Lean 4.24.0 with Mathlib](lean-4.24.0.md) | `4.24.0` | [`f897ebcf72cd`](https://github.com/leanprover-community/mathlib4/tree/f897ebcf72cd16f89ab4577d0c826cd14afaafc7) | `import Mathlib` | 2.3 GiB (`linux/amd64`) |
| [Lean 4.23.0 with Mathlib](lean-4.23.0.md) | `4.23.0` | [`37df177aaa77`](https://github.com/leanprover-community/mathlib4/tree/37df177aaa770670452312393d4e84aaad56e7b6) | `import Mathlib` | 2.1 GiB (`linux/amd64`) |
| [Lean 4.22.0 with Mathlib](lean-4.22.0.md) | `4.22.0` | [`79e94a093aff`](https://github.com/leanprover-community/mathlib4/tree/79e94a093aff4a60fb1b1f92d9681e407124c2ca) | `import Mathlib` | 2.0 GiB (`linux/amd64`) |
| [Lean 4.21.0 with Mathlib](lean-4.21.0.md) | `4.21.0` | [`308445d79850`](https://github.com/leanprover-community/mathlib4/tree/308445d7985027f538e281e18df29ca16ede2ba3) | `import Mathlib` | 2.0 GiB (`linux/amd64`) |

## Specialist libraries

| Environment | Lean compiler | Mathlib in image | Import header | Download |
| --- | --- | --- | --- | --- |
| [CSLib](cslib.md) | `4.35.0` | [`56a005855ea1`](https://github.com/leanprover-community/mathlib4/tree/56a005855ea17e0b0958f73ec801ae140b0a1679) | `import Mathlib` · `import Cslib` | 2.9 GiB (`linux/amd64`) |
| [Physlib](physlib.md) | `4.34.1` | [`d13f23b723b8`](https://github.com/leanprover-community/mathlib4/tree/d13f23b723b8a846827a245b89c10fc7d3f11612) | `import Mathlib` · `import Physlib` · `import QuantumInfo` | 3.0 GiB (`linux/amd64`) |
| [PrimeGapsLib](primegapslib.md) | `4.33.0-rc1` | [`288f16d9a071`](https://github.com/leanprover-community/mathlib4/tree/288f16d9a07189233a9bc5e1c143c38d1f3f4d37) | `import Mathlib` · `import PrimeGaps` | 2.8 GiB (`linux/amd64`) |
| [Aeneas](aeneas.md) | `4.35.0` | [`56a005855ea1`](https://github.com/leanprover-community/mathlib4/tree/56a005855ea17e0b0958f73ec801ae140b0a1679) | `import Mathlib` · `import Aeneas` | 2.9 GiB (`linux/amd64`) |
| [TauCeti](tauceti.md) | `4.36.0-rc1` | [`e3e75e86143b`](https://github.com/leanprover-community/mathlib4/tree/e3e75e86143b43849829fdcd44a39a6b0fe35234) | `import Mathlib` · `import TauCeti` | 6.2 GiB (`linux/amd64`) |

## Start a proof

Use the [quickstart](../setup/quickstart.md) for the hosted service or [run a worker offline](../setup/docker.md). The [live catalog](https://by-eureka.org/v1/environments) lists workers the hosted gateway currently serves. If your project pins another Mathlib commit, checking it in a listed worker tests compatibility with that worker's revision.

For the Lean compiler and Beam's interactive tools, [choose a public Beam image](../guides/lean-beam.md#choose-your-toolchain). Its release tags follow the toolchains Beam builds upstream.
