import EurekaEngine.Check

open Lean EurekaEngine

namespace Tests

private def entry (index : Nat) (name : Name) (theoremKind : Bool := true) : SynDecl × Name :=
  ({ (default : SynDecl) with cmdIndex := index, isTheorem := theoremKind }, name)

private def choices := #[entry 1 `A.same, entry 3 `A.helper false, entry 4 `B.same,
  entry 6 `same, entry 7 `A.«lemma.part»]

private def selected (sel : Selection) (expected : Array (Nat × Name)) : IO Unit := do
  let actual ← IO.ofExcept (resolveSelection sel choices)
  unless actual.declarations.size == expected.size &&
      expected.all (fun decl => actual.declarations.contains decl) &&
      actual.commands.toList.mergeSort == ((expected.map (·.1)).toList.eraseDups).mergeSort do
    throw <| IO.userError s!"selection returned {actual.declarations.toList}"

private def rejected (sel : Selection) (message : String) : IO Unit := do
  match resolveSelection sel choices with
  | .error actual => unless actual == message do throw <| IO.userError actual
  | .ok result => throw <| IO.userError s!"unexpected selection: {result.declarations.toList}"

def selection : IO Unit := do
  selected { names? := some #["same", "«lemma.part»"] } #[(6, `same), (7, `A.«lemma.part»)]
  selected { names? := some #["A.same"], indices? := some #[-1, 0, -4] }
    #[(1, `A.same), (7, `A.«lemma.part»)]
  selected { indices? := some #[1, -2], theoremsOnly := false } #[(3, `A.helper), (6, `same)]
  selected { names? := some #[], indices? := some #[] } #[]
  rejected { names? := some #["helper"] } "No declaration named 'helper' found"
  for i in [-5, 4] do
    rejected { indices? := some #[i] } s!"Index {i} out of range: the file has 4 selectable declarations"
  let ambiguous := resolveSelection { names? := some #["same"] } #[entry 1 `A.same, entry 4 `B.same]
  match ambiguous with
  | .error "Ambiguous name 'same': matches A.same, B.same" => pure ()
  | _ => throw <| IO.userError "an ambiguous suffix must identify both candidates"
  let sharedCommand := #[entry 1 `repeated, entry 4 `repeated, entry 4 `selected]
  let result ← IO.ofExcept (resolveSelection { indices? := some #[0, 2] } sharedCommand)
  unless result.declarations.contains (1, `repeated) &&
      result.declarations.contains (4, `selected) &&
      !result.declarations.contains (4, `repeated) do
    throw <| IO.userError "a shared command index or name widened the selection"
end Tests
