import EurekaEngine.Check

open Lean EurekaEngine

namespace Tests

private def entry (index start : Nat) (name : Name) (theoremKind : Bool := true) : SynDecl × Name :=
  let decl := Syntax.atom (.synthetic (RawPos.ofIdx start) (RawPos.ofIdx (start + 1))) "declaration"
  ({ (default : SynDecl) with cmdIndex := index, isTheorem := theoremKind, decl }, name)

private def choices := #[entry 1 11 `A.same, entry 3 31 `A.helper false, entry 4 41 `B.same,
  entry 6 61 `same, entry 7 71 `A.«lemma.part»]

private def selected (sel : Selection) (expected : Array (Nat × Nat)) : IO Unit := do
  let actual ← IO.ofExcept (resolveSelection sel choices)
  unless actual.declarationStarts.toList.eraseDups.length == expected.size &&
      expected.all (fun (_, start) => actual.declarationStarts.contains start) &&
      actual.commands.toList.mergeSort == ((expected.map (·.1)).toList.eraseDups).mergeSort do
    throw <| IO.userError s!"selection returned {actual.declarationStarts.toList}"

private def rejected (sel : Selection) (message : String) : IO Unit := do
  match resolveSelection sel choices with
  | .error actual => unless actual == message do throw <| IO.userError actual
  | .ok result => throw <| IO.userError s!"unexpected selection: {result.declarationStarts.toList}"

def selection : IO Unit := do
  selected { names? := some #["same", "«lemma.part»"] } #[(6, 61), (7, 71)]
  selected { names? := some #["A.same"], indices? := some #[-1, 0, -4] }
    #[(1, 11), (7, 71)]
  selected { indices? := some #[1, -2], theoremsOnly := false } #[(3, 31), (6, 61)]
  selected { names? := some #[], indices? := some #[] } #[]
  rejected { names? := some #["helper"] } "No declaration named 'helper' found"
  for i in [-5, 4] do
    rejected { indices? := some #[i] } s!"Index {i} out of range: the file has 4 selectable declarations"
  let ambiguous := resolveSelection { names? := some #["same"] }
    #[entry 1 11 `A.same, entry 4 41 `B.same]
  match ambiguous with
  | .error "Ambiguous name 'same': matches A.same, B.same" => pure ()
  | _ => throw <| IO.userError "an ambiguous suffix must identify both candidates"
  let sharedCommand := #[entry 1 11 `repeated, entry 4 41 `repeated, entry 4 51 `selected]
  let result ← IO.ofExcept (resolveSelection { indices? := some #[0, 2] } sharedCommand)
  unless result.includes sharedCommand[0]!.1 &&
      result.includes sharedCommand[2]!.1 &&
      !result.includes sharedCommand[1]!.1 do
    throw <| IO.userError "a shared command index or name widened the selection"
  let many := (Array.range 48).map fun i => entry 7 (3 * i + 1) (.num `Group i)
  let indices := (Array.range 24).map fun i => (46 - 2 * i : Nat)
  let result ← IO.ofExcept (resolveSelection { indices? := some (indices.map Int.ofNat) } many)
  unless (Array.range many.size).all (fun i => result.includes many[i]!.1 == (i % 2 == 0)) do
    throw <| IO.userError "a large, reverse-order selection included the wrong declarations"

  let instances := #[entry 1 11 `_instance_2_0 false, entry 4 41 `_instance_5_0 false,
    entry 5 53 `Other.instValue]
  let aliases := (({} : Std.HashMap Nat Name).insert 11 `instValue).insert 41 `Scoped.instValue
  let named : Selection := { names? := some #["instValue"], theoremsOnly := false }
  let exact ← IO.ofExcept (resolveSelection named instances aliases)
  unless exact.declarationStarts == #[11] && exact.commands.contains 1 do
    throw <| IO.userError "an exact generated name lost to a suffix match"
  let across ← IO.ofExcept (resolveSelection
    { named with names? := some #["_instance_2_0", "Scoped.instValue"], indices? := some #[-1] }
    instances aliases)
  unless across.declarationStarts == #[11, 41, 53] do
    throw <| IO.userError "reported names changed the source order for indices or displaced a position selector"
  match resolveSelection named instances (aliases.insert 11 `Root.instValue) with
  | .error "Ambiguous name 'instValue': matches Root.instValue, Scoped.instValue, Other.instValue" => pure ()
  | _ => throw <| IO.userError "ambiguous generated names must identify all matching declarations"
end Tests
