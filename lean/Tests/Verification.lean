import EurekaEngine.Verify

open Lean EurekaEngine

namespace Tests

def verification (env : Environment) : IO Unit := do
  let t := mkConst ``True
  let f := mkConst ``False
  let notTrue := mkNot t
  let implication := Expr.forallE .anonymous t f .default
  for (label, lhs, rhs, defEq, expected) in [
      ("identical statements", t, t, false, true),
      ("different statements", t, f, true, false),
      ("strict comparison", notTrue, implication, false, false),
      ("unfold Not", notTrue, implication, true, true),
      ("unbound variable", .bvar 0, f, true, false)] do
    let actual ← typesMatch env {} defEq #[] lhs rhs
    unless actual == expected do throw <| IO.userError s!"{label}: got {actual}"

  let answer := mkApp (mkConst ``Nat.pred) (mkNatLit 1)
  let zero := mkNatLit 0
  unless ← typesMatch env {} true #[] answer zero do
    throw <| IO.userError "the concrete predecessor should reduce"
  if ← typesMatch env {} true #[``Nat.pred] answer zero then
    throw <| IO.userError "an answer left open in the statement must stay opaque"

  let statement := mkApp3 (mkConst ``Eq [.succ .zero]) (mkConst ``Nat) answer zero
  let neg ← negatedType env {} #[`nonexistentAnswer, ``Nat.succ, ``Nat.pred] statement
  let .forallE name binder body _ := neg | throw <| IO.userError "expected a quantified answer"
  let abstractAnswer := mkApp (.bvar 0) (mkNatLit 1)
  let expected := mkNot (mkApp3 (mkConst ``Eq [.succ .zero]) (mkConst ``Nat) abstractAnswer zero)
  let some predInfo := env.find? ``Nat.pred | throw <| IO.userError "missing Nat.pred"
  unless name == ``Nat.pred && binder == predInfo.type &&
      body == expected && !neg.hasLooseBVars do
    throw <| IO.userError s!"unexpected quantified negation: {neg}"
  unless (← negatedType env {} #[``Nat.pred] t) == notTrue do
    throw <| IO.userError "unused answers introduced a quantifier"

/-- Compare real kernel declarations under the same public name, as in two source revisions.
The comparison reads the declaration metadata and its environment; it needs no source text. -/
private def required (env : Environment) (name : Name) (kind : String) : IO Required := do
  let some info := env.find? name | throw <| IO.userError s!"fixture declaration missing: {name}"
  let cmd : CmdInfo := {
    index := 0, stx := .missing, elabStx := .missing, startPos := 0, endPos := 0
    currNamespace := .anonymous, openDecls := [], messages := #[], trees := #[]
    wallMs := 0, heartbeats := 0, envBefore := env, envAfter := env, newConsts := #[name] }
  let syn := { (default : SynDecl) with kind, isTheorem := kind == "theorem" }
  let decl : Decl := { syn, cmd, name? := some name, userName := `Demo.item, env }
  return { decl, name, info, sorriedDef := false }

def compareDeclarations (env : Environment) : IO Unit := do
  let add ← required env ``Nat.add "def"
  let mul ← required env ``Nat.mul "def"
  let poly ← required env ``id "def"
  let bool ← required env ``Bool "inductive"
  let nat ← required env ``Nat "inductive"
  let placeholder := { add with sorriedDef := true }
  let check (label : String) (formal : Required) (candidate : Option Required)
      (error? : Option String) (negate := false) := do
    let actual ← compareDecl env {} true #[] formal candidate negate
    match error? with
    | none => unless actual.isEmpty do throw <| IO.userError s!"{label}: {actual}"
    | some expected =>
      unless actual.size == 1 && (actual[0]?.getD "").startsWith expected do
        throw <| IO.userError s!"{label}: expected {expected}, got {actual}"
  check "identical value" add (some add) none
  check "new implementation" add (some mul) (some "Definition 'Demo.item' does not match expected signature: expected value")
  check "open answer" placeholder (some mul) none
  check "negated open answer" placeholder (some mul) none true
  check "missing" add none (some "Missing required declaration 'Demo.item'")
  check "changed kind" add (some nat) (some "Kind mismatch for 'Demo.item': candidate has inductive but expected def")
  check "universe arity" add (some poly) (some "Definition 'Demo.item' does not match expected signature: universe parameters differ")
  check "unchanged constructors" bool (some bool) none
  check "different constructors" bool (some nat) (some "Definition 'Demo.item' does not match expected signature: constructors differ")
end Tests
