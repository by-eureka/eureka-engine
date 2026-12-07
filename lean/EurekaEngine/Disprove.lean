/-
Eureka Engine: `disprove`.

For each selected theorem, tries to prove its negation with the terminal tactics, and
runs `plausible` on the original statement to look for a counterexample.
-/
import Lean
import EurekaEngine.Compat
import EurekaEngine.Util
import EurekaEngine.Frontend
import EurekaEngine.Decls
import EurekaEngine.Check
import EurekaEngine.Transform

open Lean Elab Meta

namespace EurekaEngine

/-- Outcome of running one tactic against a goal. -/
inductive TacticOutcome where
  /-- The tactic closed the goal without sorry. -/
  | proved
  /-- The tactic failed; the message it produced. -/
  | failed (msg : String)

/-- The evidence obtained while trying to disprove a theorem. -/
inductive DisproofOutcome where
  | negationProved (tactic : String)
  | counterexample (report : String)
  | inconclusive

/-- The outcome string and diagnostic returned to clients. -/
def DisproofOutcome.describe : DisproofOutcome → String × String
  | .negationProved tac =>
    ("negation_proved", s!"Disprove: goal is false! Proof of negation by {tac}.")
  | .counterexample report =>
    ("counterexample", s!"Disprove: Plausible reported a counterexample.\n\n{report}")
  | .inconclusive => ("inconclusive", "Disprove: failed to prove negation.")

/-- Run tactic `tac` (source text) on a fresh goal of type `type` in the final environment. -/
def runTacticOn (p : Processed) (type : Expr) (tac : String)
    (cancelTk? : Option IO.CancelToken := none) : IO TacticOutcome := do
  checkCancellation cancelTk?
  let env := p.state.env
  let stx ← match Parser.runParserCategory env `tactic tac with
    | .ok stx => pure stx
    | .error e => return .failed s!"could not parse tactic '{tac}': {e}"
  try
    p.runCmd (cancelTk? := cancelTk?) <| Command.liftTermElabM do
      let levelNames := (collectLevelParams {} type).params.toList
      Term.withLevelNames levelNames <| Term.withoutErrToSorry do
        let goal ← mkFreshExprMVar type
        let remaining ← Tactic.run goal.mvarId! (Tactic.evalTactic stx)
        Term.synthesizeSyntheticMVarsNoPostponing
        if !remaining.isEmpty then
          return .failed s!"{remaining.length} goals remain"
        let proof ← instantiateMVars goal
        if proof.hasSorry || proof.hasExprMVar then
          return .failed "proof is incomplete"
        -- A tactic can use assumptions or placeholders through earlier declarations.
        for c in proof.getUsedConstants do
          let axioms ← Lean.collectAxioms c
          if axioms.contains ``sorryAx then
            return .failed "proof is incomplete"
          if let some axiomName := (disallowedAxioms axioms #[] #[])[0]? then
            return .failed s!"proof depends on nonstandard axiom '{axiomName}'"
        if (← Core.getMessageLog).hasErrors then
          let mut msgs : List String := []
          for m in (← Core.getMessageLog).toList do
            if m.severity == .error then
              let s : String ← m.data.toString
              msgs := msgs ++ [s]
          return .failed ("\n".intercalate msgs)
        return .proved
  catch e =>
    if toString e == timeoutMarker then throw e
    return .failed (toString e)

/-- Run `plausible` on the statement; returns the counterexample report if one was found. -/
def plausibleCounterexample (p : Processed) (type : Expr)
    (cancelTk? : Option IO.CancelToken := none) : IO (Option String) := do
  match ← runTacticOn p type "plausible" cancelTk? with
  | .proved => return none
  | .failed msg =>
    if (msg.splitOn "Found a counter-example").length > 1 then return some (trim msg) else return none

def disprove : Tool := fun base args cancelTk? => do
  let t0 ← tryIO nowMs
  let content ← Args.str args "content"
  let common ← CommonArgs.parse args
  let sel ← Selection.parse args
  let tactics := (← Args.strList? args "terminal_tactics").getD #["grind"]
  let cfg := common.toConfig cancelTk?
  let p ← runProcess base cfg content common.timeoutSeconds
  let decls ← tryIO (collectDecls p)
  let chosen ← selectedDecls base cfg content sel p decls
  let mut results : Array (String × Json) := #[]
  let mut outcomes : Array (String × Json) := #[]
  let mut negated : Array (String × Json) := #[]
  let mut disproved : Array String := #[]
  let mut tool : Msgs := {}
  for d in chosen do
    if !d.syn.isTheorem then continue
    let some n := d.name? | continue
    let some ci := d.env.find? n | continue
    -- Keep the named universes shared by the statement, its negation, and the tactic scope.
    let negType := mkNot ci.type
    let negStr ← tryIO <| runMetaIn p.state.env (mergeOptions p.opts common.ppOptions) do
      return (← ppExpr negType).pretty
    negated := negated.push (toString d.userName, Json.str negStr)
    let mut outcome := DisproofOutcome.inconclusive
    -- A counterexample search first, then the terminal tactics on the negation.
    if let some report ← tryLeanIO common.timeoutSeconds
        (plausibleCounterexample p ci.type cancelTk?) then
      outcome := .counterexample report
    else
      for tac in tactics do
        match ← tryLeanIO common.timeoutSeconds (runTacticOn p negType tac cancelTk?) with
        | .proved =>
          outcome := .negationProved tac
          break
        | .failed _ => pure ()
    let (kind, message) := outcome.describe
    results := results.push (toString d.userName, Json.str message)
    outcomes := outcomes.push (toString d.userName, Json.str kind)
    if kind != "inconclusive" then disproved := disproved.push (toString d.userName)
  let t1 ← tryIO nowMs
  let fields ← tryLeanIO common.timeoutSeconds do
    checkCancellation cancelTk?
    baseResponse p tool #[("parse_ms", p.elabMs), ("total_ms", t1 - t0)]
  return Json.mkObj <| fields.toList ++ [
    ("results", Json.mkObj results.toList), ("disproof_outcomes", Json.mkObj outcomes.toList),
    ("negated", Json.mkObj negated.toList),
    ("disproved_theorems", toJson disproved)]

end EurekaEngine
