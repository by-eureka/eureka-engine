# Tool reference

The worked tool examples run on [Lean 4.35.0 with Mathlib](../environments/lean-4.35.0.md), the same worker used in the [quickstart](../setup/quickstart.md) and [self-hosting guide](../setup/installation.md). To use a different installed version, set `environment` in the HTTP body or Python call, or pass `--environment` to the CLI. Match the imports and Mathlib revision to [your project](../environments/index.md#match-an-existing-project).

## Check and verify

- [check](check.md) elaborates a file and reports Lean diagnostics and unfinished declarations.
- [verify_proof](verify_proof.md) compares a candidate with a separately supplied formal statement. [Work through an example](../guides/verify-a-proof.md).
- [disprove](disprove.md) attempts to prove a statement's negation.

## Understand a proof

- [extract_decls](extract_decls.md) splits a file into declarations and records their dependencies.
- [extract_proof_states](extract_proof_states.md) reports goals by line. [Trace a type error in a six-line proof](../guides/debug-a-proof.md).
- [extract_theorems](extract_theorems.md) is the older theorem-only interface. Use `extract_decls` for new integrations.

## Edit a file

- [rename](rename.md) changes declaration names. [theorem2lemma](theorem2lemma.md) changes declaration keywords.
- [theorem2sorry](theorem2sorry.md) replaces theorem proofs with placeholders. [have2sorry](have2sorry.md) replaces local `have` proofs.
- [have2lemma](have2lemma.md) lifts local facts into lemmas. [sorry2lemma](sorry2lemma.md) turns proof holes into separate goals.
- [merge](merge.md) combines multiple documents. [normalize](normalize.md) standardizes formatting.

## Improve a proof

- [repair_proofs](repair_proofs.md) tries to fill broken proofs. [simplify_theorems](simplify_theorems.md) attempts to shorten proofs.
- Check the output with [verify_proof](verify_proof.md). For unexpected results, see [tool troubleshooting](troubleshooting.md).
