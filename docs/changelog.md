# Changelog

## 0.1.0 (October 2026)

First release: all sixteen AXLE tools (`verify_proof`, `check`, `extract_decls`,
`extract_theorems`, `extract_proof_states`, `rename`, `theorem2lemma`, `theorem2sorry`,
`merge`, `simplify_theorems`, `repair_proofs`, `have2lemma`, `have2sorry`, `sorry2lemma`,
`disprove`, `normalize`) with AXLE's request and response formats; `verify_proof` gains the
`use_comparator` option (Lean FRO's Comparator as a second judge). Environments: Lean 4.21.0
through 4.35.0 with Mathlib, CSLib, Physlib and PrimeGapsLib, each a Docker image with the
engine compiled for its toolchain. Gateway with API keys, per-identity limits, a response cache,
machine-readable docs and `/v1/status`.
