# Changelog

## 2026-10-20

- Added the `tauceti` environment: [TauCeti](https://github.com/TauCetiProject/TauCeti), the
  Lean FRO's AI-written library downstream of Mathlib (about 17,000 modules), with Mathlib on Lean
  4.36.0-rc1; default header `import Mathlib` + `import TauCeti`. The root module is generated at
  build time; the few modules whose names clash with Mathlib are left out and listed as
  `excluded_modules` on `/v1/environments` and on the Environments page.

## 2026-10-19

- Added the `aeneas` environment: the Lean backend of [Aeneas](https://github.com/AeneasVerif/aeneas)
  (verification of Rust programs) with Mathlib on Lean 4.35.0; default header `import Mathlib` +
  `import Aeneas`.
- Fixed a worker crash on Lean 4.21 to 4.24 (every request died with an internal panic): the
  request deadline is now a per-request task instead of a shared polled reference.
- `GET /v1/catalog` lists the whole catalog with `available` and `validated` flags.
- Rate limits per identity, client-supplied `X-Request-Id`.

## 0.1.0 (October 2026)

First release: all sixteen AXLE tools (`verify_proof`, `check`, `extract_decls`,
`extract_theorems`, `extract_proof_states`, `rename`, `theorem2lemma`, `theorem2sorry`,
`merge`, `simplify_theorems`, `repair_proofs`, `have2lemma`, `have2sorry`, `sorry2lemma`,
`disprove`, `normalize`) with AXLE's request and response formats; `verify_proof` gains the
`use_comparator` option (Lean FRO's Comparator as a second judge). Environments: Lean 4.21.0
through 4.35.0 with Mathlib, CSLib, Physlib and PrimeGapsLib, each a Docker image with the
engine compiled for its toolchain. Gateway with API keys, per-identity limits, a response cache,
machine-readable docs and `/v1/status`.
