# verify_proof

Validate a candidate Lean theorem and check that it conforms to the given formal statement. Structure declarations preserve field defaults, including inherited values and the syntax of default tactics. A default value left with a `sorry` can be filled. With `use_def_eq=true`, Lean can verify equivalent default value expressions by reduction.

## HTTP API

[Choose your gateway](../setup/configuration.md#choose-your-gateway) and set its credential in `AXLE_API_KEY`. Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/verify_proof" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" \
    -d '{"content": "import Mathlib\ntheorem citation_needed : 1 = 1 := rfl", "formal_statement": "import Mathlib\ntheorem citation_needed : 1 = 1 := by sorry", "environment": "lean-4.35.0"}' | jq
```

## Example Response

The candidate fills the reference theorem `citation_needed` with `rfl`. Verification returns `okay: true` and an empty `failed_declarations` list.

??? "View JSON fields from this run"
    ```json
    {
      "content": "import Mathlib\ntheorem citation_needed : 1 = 1 := rfl\n",
      "failed_declarations": [],
      "lean_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      },
      "okay": true,
      "tool_messages": {
        "errors": [],
        "infos": [],
        "warnings": []
      }
    }
    ```

## "Find the Answer" Problems

The primary use case of `verify_proof` is simple: pass in a formal statement and a candidate solution, and check that the candidate is a valid proof of the formal statement.

However, some questions take a different format, like:

> Find `x` such that `x * x = 4`.

> Prove or disprove that the sum of `1/p` over prime `p` converges.

We call such examples "find the answer" problems. Typically, the way we formalize this in Lean is as follows:

```
def answer : Nat := sorry

theorem question (n : Nat) : P n ↔ n = answer := sorry
```
for some predicate `P`. That is, the formal statement contains a sorried-definition that needs to be filled in, in addition to the main theorem statement. A simple candidate solution might look like this:

```
def answer : Nat := 3

theorem question (n : Nat) : n = 2 + 1 ↔ n = answer := by grind [answer]
```

`verify_proof` handles such cases:

1. Definitions that are sorried out in the formal statement can take on any value in the candidate and still pass verification.

2. With `use_def_eq=true`, the verifier keeps answer definitions abstract when comparing signatures and fixed definition bodies. This applies through aliases and at every universe instantiation. For example, if `namedAnswer` is defined as `answer`, the signatures `namedAnswer = 0` and `answer = 0` agree symbolically. The verifier compares both signatures before using the submitted value of `answer`.

3. To disprove such a problem, set `verify_negation`. The disproof must show that no answer satisfies the theorem: the negated theorem universally quantifies over the sorried definitions. See the `verify_negation` parameter for details.

Note that `verify_proof` does not perform any checks on the form of `answer`. This is important because it is easy to find an "answer" that trivially satisfies the theorem statement. The main challenge is in finding a "closed-form solution" to the question statement. But what counts as a "closed-form solution" is ambiguous and perhaps a philosophical question that cannot be answered in Lean, so we do not address it here. This is a common point of discussion among the community, and we recommend visiting the [Lean Zulip](https://leanprover.zulipchat.com) for more information on this point.

## Structure and Class Declarations

Preserve the names and order of fields in structures and classes declared in the formal statement. Named parent projections, such as `Child.toParent`, must also keep their names and types. Public projections must remain public in the candidate.

## See Also

In the interest of scalability, `verify_proof` trusts the Lean environment to behave correctly. That's usually fine, but a sufficiently creative adversary can exploit this to make invalid proofs appear valid with Lean metaprogramming.

This is a known limitation that we don't expect to address, since the alternatives below cover adversarial use cases.

If you're verifying untrusted code, consider additionally using these other resources which perform a similar check. These run proofs in isolated environments and are less susceptible to known exploits, at the cost of speed:

- [lean4checker](https://github.com/leanprover/lean4checker): Lean FRO-developed .olean verifier
- [Comparator](https://github.com/leanprover/comparator): Lean FRO-developed gold standard for proof judges
- [SafeVerify](https://github.com/GasStationManager/SafeVerify): battle-tested public proof checker

We recommend reading the [Lean4 reference page on this topic](https://lean-lang.org/doc/reference/latest/ValidatingProofs/) for more discussion.

See the corresponding [Github issue](https://github.com/AxiomMath/axiom-lean-engine/issues/2).

## Input Parameters

??? "`formal_statement` · str · required · Sorried theorem to verify against"
    The formal statement defines what the proof must satisfy. It should contain
    `sorry` placeholders where proofs are expected. AXLE extracts all declarations
    from this and checks that `content` provides valid implementations.

    ```lean
    -- formal_statement: defines the theorem signature
    import Mathlib
    theorem add_comm (a b : Nat) : a + b = b + a := by sorry
    ```

    ```lean
    -- content: provides the actual proof
    import Mathlib
    theorem add_comm (a b : Nat) : a + b = b + a := Nat.add_comm a b
    ```

    Definitions and other declarations are also checked—if `formal_statement`
    contains `def foo := 5` or `opaque foo : Nat := 5`, the candidate must preserve its declaration kind and value.

??? "`content` · str · required · Candidate proof to verify"
    The Lean source code containing the proof(s) to validate against the formal statement.

??? "`permitted_sorries` · list · Theorems allowed to contain `sorry`"
    Use this when your proof relies on helper lemmas you haven't proven yet.
    Theorems listed here won't trigger proof-related errors, so errors and disallowed axioms inside
    them go unnoticed. Their statements are still checked.
    This includes theorems emitted by command macros. For a hygienic theorem, use its document key from `extract_theorems`.

    ```python
    result = await axle.verify_proof(
        formal_statement="...",
        content="...",
        permitted_sorries=["helper_lemma"],
    )
    ```

    Names not present in the code are silently ignored.

    This option is also useful for enabling tactics like `native_decide`, which introduce extra axioms:

    - **Lean 4.28.0 and below:** include `Lean.trustCompiler`, `Lean.ofReduceBool`, and `Lean.ofReduceNat`.
    - **Lean 4.29.0 and above:** `native_decide` axioms were reworked (see [here](https://github.com/leanprover/lean4/pull/12217)). Use glob patterns, e.g. `<theorem_name>._native.native_decide.*`, to allow all `native_decide`-related axioms for a given theorem.

    **Note:** glob patterns do not defend against an adversary deliberately crafting malicious axioms with matching names, so we don't recommend using them with untrusted code.

??? "`mathlib_options` · bool · default: `False` · Enable Mathlib options"
    If true, enables conventional Mathlib options. This toggle sets `linter.mathlibStandardSet` to true, `autoImplicit` to false, `relaxedAutoImplicit` to false, and `pp.unicode.fun` to true. It also runs the `#lint` environment linters and reports their findings in `lean_messages`.

??? "`run_env_linters` · bool · default: `False` · Run environment linters"
    If true, runs the `#lint` environment linters (such as `docBlame`, `simpNF` and `unusedArguments`) on the file's declarations and reports their findings in `lean_messages`. It changes no Lean options. `mathlib_options` also runs them.

??? "`global_options` · dict · Lean option overrides"
    A dictionary of Lean options (JSON format), applied to everything the request parses and elaborates, on top of the defaults and the `mathlib_options` preset. For example, `{"maxHeartbeats": 400000}` raises the elaboration heartbeats budget.

    Each name must be a registered Lean option, and its value must match the type the option was declared with: a boolean, an integer, or a string.

    For pretty-printer overrides on the tools that pretty-print output, see `delab_options`.

??? "`use_def_eq` · bool · default: `True` · Use definitional equality for type comparison"
    When `false`, types are compared at face value (faster, but may very rarely reject valid proofs).

    When `true`, types are compared after kernel reduction. However, locally-defined `def`s whose body is `sorry` and that appear in the type being compared are **not unfolded** during that reduction (in either file).

    If the formal `def` is sorried, its body is not checked; the candidate may supply a concrete definition, provided the type still matches.

    For example:

    ```lean
    -- formal_statement
    def F : Nat → Type := sorry
    theorem T : ∀ n, Nonempty (F n) := sorry

    -- content
    def F : Nat → Type := fun _ => Unit
    theorem T : ∀ n, Nonempty (F n) := fun n => ⟨()⟩
    ```

??? "`verify_negation` · bool · default: `False` · Also check whether `content` proves the negation of the statement"
    When `true`, AXLE additionally checks whether `content` proves the *negation* of
    `formal_statement` (i.e. disproves it) and reports the result in the `negation`
    field. `negation.okay` is `true` when `content` is a valid proof of the negation. If `formal_statement` has no named theorem, `negation.okay` is `false` and the response explains why.

    For ["find the answer" problems](#find-the-answer-problems), the sorried `def`s in
    `formal_statement` represent answers the statement claims exist. The negation
    universally quantifies over them: for `def answer : T := sorry` and
    `theorem main : P answer`, the disproof must prove `theorem main : ∀ answer : T, ¬ P answer`.
    The quantifiers follow declaration order. If one answer has type `Fin (bound + 1)` and `bound` is an earlier answer, the disproof quantifies over `bound` first.
    The verifier expands local transparent definitions that depend on quantified answers in the theorem statement and in answer types. For example, if `abbrev chosen := answer`, the disproof of `P chosen` proves `∀ answer : T, ¬ P answer`.

    The disproof can omit the answer definitions and transparent definitions derived from them. It must preserve answer-independent definitions and any derived definitions it supplies.

    Limitations:

    - Negation verification fails if the negated type still depends on an answer. This includes universe-polymorphic answers and answers that remain in constructor types.
    - The verifier leaves fixed opaque definitions folded.
    - When `formal_statement` contains several theorems, each is negated independently. This may be logically inconsistent but is out of the scope of `verify_proof`.

??? "`allow_statement_axioms` · bool · default: `False` · Allow `content` to use axioms declared in `formal_statement`"
    By default, `content` may only use the standard axioms `propext`, `Quot.sound`, and
    `Classical.choice`. When `true`, it may also use any axiom declared in `formal_statement`.
    `content` must redeclare each such axiom it uses, with the same name, universe parameters,
    and type. Types are compared at face value, regardless of `use_def_eq`.
    The same rule applies to assumptions used indirectly, including those in the type of another axiom or a local constructor.
    When an assumption fails this check, `failed_declarations` names the declaration that depends on it.

    ```lean
    -- formal_statement
    axiom ax : 1 = 2
    theorem t : 1 = 2 := sorry

    -- content
    axiom ax : 1 = 2
    theorem t : 1 = 2 := ax
    ```

    Axioms that `content` does not use are not checked, and need not be redeclared. Axioms
    that `formal_statement` only imports are not allowed. The option also applies to the
    negation check when `verify_negation` is set.

??? "`allow_bv_decide` · bool · default: `False` · Allow the axioms that `bv_decide` generates"
    By default, proofs that use `bv_decide` are rejected, because the tactic adds an axiom. When
    `true`, `content` may also use the axioms that `bv_decide` generates. Any other axiom is still
    rejected. Has no effect before Lean 4.29.0.

??? "`use_comparator` · bool · default: `False` · Also judge the proof with Lean FRO's Comparator (Eureka extension)"
    If `true`, after the elaborator-level verification the proof is judged again by [Comparator](https://github.com/leanprover/comparator), the Lean FRO's gold-standard proof judge: the formal statement and the candidate are built in sandboxes, both environments are exported and the candidate is replayed through the Lean kernel, so a proof that fools the elaborator with metaprogramming cannot pass. The verdict is returned in the `comparator` field; a rejection sets `okay` to `false`. The Comparator bundled with Lean 4.35 and later also checks statements that have named `def` holes without theorems. The gateway uses the template's Mathlib import and preserves the submitted Lean bodies.

    Comparator runs on the gateway host and takes tens of seconds to minutes. It is only available for the environment whose toolchain matches the host's Comparator build (`lean-4.33.0` on by-eureka.org); elsewhere the field reports `unavailable` and `okay` is left to the elaborator-level check. This option does not exist in AXLE.

??? "`ignore_imports` · bool · default: `True` · Ignore import mismatches"
    Controls import statement handling:

    - `true` (default): Ignore the imports in `content` and substitute the environment's default header. This uses the pre-built cached environment, so it is fast. The substituted code is returned in the `content` field.
    - `false`: Process the imports in `content` exactly as written. This is significantly slower (the cached environment cannot be reused) and may produce inconsistent or incorrect results if a required dependency such as `Mathlib.Tactic` is missing. A warning is returned in these cases. See the troubleshooting page for more details.

??? "`environment` · str · required · Lean environment or version"
    Choose the environment whose compiler and libraries match the project. Use the exact ID returned by `GET /v1/environments` on the gateway that will run the proof.

??? "`timeout_seconds` · number · default: `120` · Max execution time in seconds"
    Worker execution budget in seconds. Queueing can extend the total wait. The gateway defaults to 120 seconds and caps ordinary requests at 900 seconds unless the operator configures different limits.

## Output Fields

??? "`okay` · bool · True if proof passes verification"
    Returns `true` if the candidate proof is valid and matches the formal statement. Check `tool_messages.errors` for details when `false`.

??? "`content` · string · Processed Lean code"
    The Lean code that was actually processed. May differ from input if `ignore_imports=true` caused header injection.

??? "`source_map` · dict · optional · Body coordinates after import substitution"
    Present when the default header replaced the input header. The same Lean body starts at `input` in the request and at `content` in the processed result. Each position has a 1-based `line` and a 0-based `column` counted in Unicode characters. Positions before the body in the processed header cannot be mapped to the input.

??? "`lean_messages` · dict · Messages from Lean compiler"
    Messages from the Lean compiler with `errors`, `warnings`, and `infos` lists.
    Errors here indicate invalid Lean code (syntax errors, type errors, etc.); an empty `errors` list means the code compiles.

    If the tool allows declaration selection and a `names`/`indices` selection is given, elaboration is skipped for the proofs of unselected declarations, so this field reflects only the selected declarations and is otherwise incomplete.

??? "`tool_messages` · dict · Messages from verify_proof tool"
    Messages from the AXLE verification tool with `errors`, `warnings`, and `infos` lists.

    Errors here mean `content` was compiling Lean code, but not a satisfactory proof of `formal_statement`.
    Common errors include: "Missing required declaration", "does not match expected signature", "uses sorry".

??? "`failed_declarations` · list · Declaration names that failed validation"
    List of declaration names that have compilation or validation errors. These are declarations that do not compile, use `sorry`, use disallowed axioms, etc. A file-level validation finding (e.g. use of `open private`) marks every declaration in the file as failed.

??? "`negation` · dict · optional · Result of verifying `content` against the negation of `formal_statement`"
    Present only when `verify_negation` is `true`. Reports whether `content` is a proof
    of the *negation* of `formal_statement` — i.e. whether it disproves the statement —
    with the same `okay`, `tool_messages`, and `failed_declarations` fields, computed
    against the negated theorem types.

    `negation.okay` is `true` when `content` is a valid proof of the negation.
    For ["find the answer" problems](#find-the-answer-problems), the sorried defs in
    `formal_statement` are universally quantified in the negated theorem types and
    are not required in `content`; see `verify_negation` above.

??? "`timings` · dict · Execution timing breakdown"
    Timing information in milliseconds for various stages of processing.

??? "`comparator` · dict · optional · Comparator's verdict, when `use_comparator` is set"
    `{okay, verdict, report}`: `verdict` is `accepted`, `rejected`, `error` (Comparator could not finish, e.g. a build problem) or `unavailable` (Comparator cannot run for this environment); `report` is the tail of Comparator's output.

## Verification Error Messages

Signature mismatches preserve the types of overloaded numerals in the expected and actual expressions.

`tool_messages.errors` will match one of the following patterns:

| Pattern | Meaning |
|---------|---------|
| `Missing required declaration '{name}'` | A symbol in `formal_statement` is missing from `content` |
| `Kind mismatch for '{name}': candidate has {X} but expected {Y}` | Mismatch between definition kinds (e.g., `theorem` vs `def`) |
| `Visibility mismatch for '{name}': candidate declaration is private but expected public` | A public declaration in the statement is private in the candidate and cannot be imported |
| `Theorem '{name}' does not match expected signature: expected {X}, got {Y}` | Type of theorem has been changed |
| `Definition '{name}' does not match expected signature: expected {X}, got {Y}` | Type or value of definition has been changed |
| `Unsafe function '{name}' detected` | Use of an `unsafe` function |
| `In '{name}': Axiom '{axiom}' is not in the allowed set of standard axioms` | Use of a disallowed axiom |
| `Declaration '{name}' is incomplete (uses 'sorry' or has errors)` | Theorem is not proven. This error indicates one of two things: an explicit `sorry`, or an error while elaborating the proof. |
| `Candidate uses banned 'open private' command` | Use of disallowed `open private` command |

## Python API

Install `axiom-axle` and set the [URL and credential for your gateway](../setup/configuration.md#choose-your-gateway).

```python
import asyncio
import os
from axle import AxleClient

async def main():
    url = os.environ["AXLE_API_URL"]
    async with AxleClient(url=url) as client:
        result = await client.verify_proof(
            content=(
                'import Mathlib\n'
                'theorem citation_needed : 1 = 1 := rfl'
            ),
            formal_statement=(
                'import Mathlib\n'
                'theorem citation_needed : 1 = 1 := by sorry'
            ),
            environment='lean-4.35.0',
        )
        print(result)

asyncio.run(main())
```

??? "Additional client options"
    Inside an async client context, `axle` is your AxleClient instance. Supply your own Lean source strings for file variables.

    ```python
    result = await axle.verify_proof(
        formal_statement="import Mathlib\ntheorem citation_needed : 1 = 1 := by sorry",
        content="import Mathlib\ntheorem citation_needed : 1 = 1 := rfl",
        environment="lean-4.35.0",
        permitted_sorries=["helper"],  # Optional
        mathlib_options=False,          # Optional
        ignore_imports=True,          # Optional
        timeout_seconds=120,           # Optional
    )

    print(result.okay)  # True if proof is valid
    print(result.content)  # The processed Lean code
    ```

## CLI

Install `axiom-axle` and [select the same gateway](../setup/configuration.md#choose-your-gateway) in your shell.

```bash
# Basic usage
axle verify-proof statement.lean proof.lean --environment lean-4.35.0
# With permitted sorries
axle verify-proof statement.lean proof.lean --permitted-sorries helper1,helper2 --environment lean-4.35.0
# Pipeline usage
cat proof.lean | axle verify-proof statement.lean - --environment lean-4.35.0
# Exit non-zero if proof is invalid
axle verify-proof statement.lean proof.lean --strict --environment lean-4.35.0
# Use in shell conditionals
if axle verify-proof statement.lean proof.lean --strict --environment lean-4.35.0 > /dev/null; then
    echo "Proof valid"
fi
# Specify different environment
axle verify-proof statement.lean proof.lean --environment lean-4.25.1
```

## Related guides

- [Verify a candidate against a statement](../guides/verify-a-proof.md)
- [Verify a proof in CI](../guides/verify-in-ci.md)
- [Choose an environment](../environments/index.md)
- [All tools](index.md)
- [Run a worker locally](../setup/docker.md)
