# Tool reference

Every tool accepts a Lean environment. Pick [the version and library](../environments/index.md) that match the source you are working with. To send your first request, see the [quickstart](../setup/quickstart.md).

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
