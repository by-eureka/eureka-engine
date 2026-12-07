import EurekaEngine.Disprove

open Lean EurekaEngine

namespace Tests

def disproofAttempts (env : Environment) : IO Unit := do
  let base : BaseEnv := { name := "core", headerText := "import Init", imports := #[{module := `Init}], env }
  let source := "import Init\ntheorem unfinished : False := sorry\n" ++
    "theorem inherited : False := unfinished\ntheorem honest : True := trivial\n" ++
    "axiom assumed : True\ntheorem conditional : True := assumed"
  let p ← process base {} source
  for (goal, tactic, failure) in [
      (mkConst ``True, "exact honest", none), (mkNot (mkConst ``False), "decide", none),
      (mkConst ``True, "exact Classical.choice (Nonempty.intro True.intro)", none),
      (mkConst ``True, "exact assumed", some "nonstandard axiom 'assumed'"),
      (mkConst ``True, "exact conditional", some "nonstandard axiom 'assumed'"),
      (mkConst ``True, "skip", some "1 goals remain"),
      (mkConst ``True, "first | exact honest | sorry", none),
      (mkConst ``False, "sorry", some "proof is incomplete"),
      (mkConst ``False, "exact unfinished", some "proof is incomplete"),
      (mkConst ``False, "exact inherited", some "proof is incomplete"),
      (mkConst ``True, "unknown_disproof_tactic", some "could not parse tactic"),
      (mkConst ``False, "exact True.intro", some "Type mismatch")] do
    match ← runTacticOn p goal tactic, failure with
    | .proved, none => pure ()
    | .failed message, some expected =>
      unless (message.toLower.splitOn expected.toLower).length > 1 do
        throw <| IO.userError s!"{tactic}: expected {expected}, got {message}"
    | .proved, some expected => throw <| IO.userError s!"{tactic}: accepted proof, expected {expected}"
    | .failed message, none => throw <| IO.userError s!"{tactic}: {message}"

  -- These fixtures exercise the optional tactic's reporting contract without downloading Mathlib.
  for (implementation, expected) in [
      ("exact True.intro", none), ("fail \"no samples available\"", none),
      ("fail \"Found a counter-example: x = 7\"", some "Found a counter-example: x = 7")] do
    let fixture ← process base {} ("import Init\nmacro \"plausible\" : tactic => `(tactic| " ++ implementation ++ ")")
    let actual ← plausibleCounterexample fixture (mkConst ``True)
    match expected, actual with
    | none, none => pure ()
    | some text, some report => unless (report.splitOn text).length > 1 do throw <| IO.userError report
    | _, _ => throw <| IO.userError s!"{implementation}: unexpected counterexample report {actual}"

  let args := Json.mkObj [("content", toJson (source ++ "\ndef irrelevant : Nat := 1")),
    ("theorems_only", toJson false), ("terminal_tactics", toJson #["exact fun _ => inherited", "skip", "decide"])]
  let .ok result ← (disprove base args none).run | throw <| IO.userError "could not disprove the selected theorems"
  let found ← IO.ofExcept (result.getObjValAs? (Array String) "disproved_theorems")
  let outcomes ← IO.ofExcept (result.getObjVal? "disproof_outcomes")
  let verdicts ← IO.ofExcept (result.getObjVal? "results")
  let honest ← IO.ofExcept (verdicts.getObjValAs? String "honest")
  let inherited ← IO.ofExcept (verdicts.getObjValAs? String "inherited")
  unless found == #["unfinished", "inherited"] && honest == "Disprove: failed to prove negation." &&
      inherited == "Disprove: goal is false! Proof of negation by decide." && (verdicts.getObjVal? "irrelevant").isOk == false do
    throw <| IO.userError s!"unexpected verdicts: {verdicts.compress}"
  unless outcomes == Json.mkObj [("unfinished", toJson "negation_proved"),
      ("inherited", toJson "negation_proved"), ("honest", toJson "inconclusive"),
      ("conditional", toJson "inconclusive")] do
    throw <| IO.userError s!"unexpected disproof outcomes: {outcomes.compress}"
  unless (DisproofOutcome.counterexample "x := ()").describe ==
      ("counterexample", "Disprove: Plausible reported a counterexample.\n\nx := ()") do
    throw <| IO.userError "the response lost the counterexample report"

def disproofUniverses (env : Environment) : IO Unit := do
  let base : BaseEnv :=
    { name := "core", headerText := "import Init", imports := #[{ module := `Init }], env }
  let claim := "theorem impossible.{u} : ∀ α : Type u, α → False := sorry\n"
  let tactic := "exact fun h => h PUnit.{u + 1} PUnit.unit"
  let args := Json.mkObj [("content", toJson ("import Init\n" ++ claim)),
    ("terminal_tactics", toJson #[tactic])]
  let .ok result ← (disprove base args none).run
    | throw <| IO.userError "could not disprove the universe-polymorphic theorem"
  let outcomes ← IO.ofExcept (result.getObjVal? "disproof_outcomes")
  let negated ← IO.ofExcept (result.getObjVal? "negated")
  let statement ← IO.ofExcept (negated.getObjValAs? String "impossible")
  let checked ← process base {} ("import Init\nuniverse u\nexample : " ++ statement ++
    " := by " ++ tactic ++ "\n")
  unless outcomes == Json.mkObj [("impossible", toJson "negation_proved")] &&
      !checked.hasErrors do
    let errors := (← checked.leanMessages).errors
    throw <| IO.userError s!"could not reuse the negation {statement}: {errors}\n{result}"

end Tests
