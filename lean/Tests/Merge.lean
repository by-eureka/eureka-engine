import EurekaEngine.Merge

open Lean EurekaEngine

namespace Tests

def mergeComparisons (env : Environment) : IO Unit := do
  let t := mkConst ``True
  let f := mkConst ``False
  let zero := mkNatLit 0
  let predOne := mkApp (mkConst ``Nat.pred) (mkNatLit 1)
  let entry : MergeDecl := {
    doc := 0, name := `item, kind := "def", isTheorem := false, type := mkNot t, value? := some zero
    env, text := "", clean := true, deps := #[], pos := 0 }
  let implication := Expr.forallE .anonymous t f .default
  for (label, other, defeq, expected) in [
      ("same type", entry.type, false, true), ("strict", implication, false, false),
      ("unfold Not", implication, true, true), ("different", f, true, false),
      ("foreign constant", mkConst `Unavailable, true, false), ("loose variable", .bvar 0, true, false)] do
    unless sameType defeq entry {entry with type := other} == expected do throw <| IO.userError label
  for (label, lhs, rhs, defeq, expected) in [
      ("both absent", none, none, true, true), ("missing value", some zero, none, true, false),
      ("extra value", none, some zero, true, false), ("same value", some zero, some zero, false, true),
      ("strict value", some zero, some predOne, false, false), ("reduce predecessor", some zero, some predOne, true, true),
      ("foreign value", some zero, some (mkConst `Unavailable), true, false), ("open value", some zero, some (.bvar 0), true, false)] do
    unless sameValue defeq {entry with value? := lhs} {entry with value? := rhs} == expected do throw <| IO.userError label

def mergeDecisions (env : Environment) : IO Unit := do
  let base : BaseEnv := { name := "core", headerText := "import Init", imports := #[{module := `Init}], env }
  let named := "import Init\nnamespace Ω\ndef x := 7\ndef y := x\ndef keep (x : Nat) := x\nend Ω\n"
  let p ← process base {} named
  unless (← renameDocument p #[]) == named do throw <| IO.userError "empty rename changed the file"
  let renamed := named.replace "def x :=" "def z :=" |>.replace "def y := x" "def y := z"
  unless (← renameDocument p #[(`Ω.x, `Ω.z)]) == renamed do throw <| IO.userError "renamed a shadowed variable or missed a reference"
  let incomplete := "theorem item : True := sorry"
  let complete := "theorem item : True := True.intro"
  for (first, second, alternatives, expected) in [
      (incomplete, complete, false, complete), (complete, incomplete, false, complete),
      (incomplete, complete, true, complete ++ "\n\n/-\n-- alternative\n" ++ incomplete ++ "\n-/"),
      (incomplete, incomplete, false, incomplete ++ "\n\n/-\n-- unsuccessful attempt\n" ++ incomplete ++ "\n-/")] do
    let args := Json.mkObj [("documents", toJson #[first, second]), ("include_alts_as_comments", toJson alternatives)]
    match ← (merge base args none).run with
    | .error e => throw <| IO.userError e.toJson.compress
    | .ok result =>
      let actual ← IO.ofExcept (result.getObjValAs? String "content")
      unless actual == "import Init\n\n" ++ expected ++ "\n" do throw <| IO.userError s!"wrong merged source: {repr actual}"
  for (args, message) in [(Json.mkObj [], "List[String]"), (Json.mkObj [("documents", toJson (#[] : Array String))], "at least one document")] do
    match ← (merge base args none).run with
    | .error (.user e) => unless (e.splitOn message).length > 1 do throw <| IO.userError e
    | _ => throw <| IO.userError "expected an invalid document list"

  let original := "theorem first : ¬False := sorry"
  for (other, defEq, expected) in [
      ("theorem alternate : False → False := id", true, "theorem first : False → False := id"),
      ("theorem alternate : False → False := id", false, original ++ "\n\ntheorem alternate : False → False := id"),
      ("theorem alternate : ¬False := first", true,
       original ++ "\n\n/-\n-- unsuccessful attempt\ntheorem first : ¬False := first\n-/")] do
    let args := Json.mkObj [("documents", toJson #[original ++ "\n" ++ other]), ("use_def_eq", toJson defEq)]
    let .ok result ← (merge base args none).run | throw <| IO.userError "could not merge local aliases"
    let actual ← IO.ofExcept (result.getObjValAs? String "content")
    unless actual == "import Init\n\n" ++ expected ++ "\n" do throw <| IO.userError s!"local alias: {actual}"

  let first := "def val : Nat := 1\ndef twice := val + val"
  let second := "set_option pp.universes true\ndef val : Nat := 2\ndef twice := val + val\ndef val_1 : Nat := 7"
  let args := Json.mkObj [("documents", toJson #[first, second])]
  let .ok combined ← (merge base args none).run | throw <| IO.userError "could not merge conflicting definitions"
  let source ← IO.ofExcept (combined.getObjValAs? String "content")
  for part in ["def val_1 : Nat := 7", "def val_2 : Nat := 2", "def twice_1 := val_2 + val_2", "set_option pp.universes true"] do
    unless (source.splitOn part).length > 1 do throw <| IO.userError s!"missing {part} in {source}"

end Tests
