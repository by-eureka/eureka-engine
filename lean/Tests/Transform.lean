import EurekaEngine.Transform

open Lean EurekaEngine

namespace Tests

private def initBase (env : Environment) : IO BaseEnv := do
  let input := Parser.mkInputContext "import Init\n" "<header>"
  let (header, _, _) ← Parser.parseHeader input
  return { name := "core", headerText := "import Init", imports := Elab.headerToImports header, env }

private def transform (base : BaseEnv) (tool : Tool) (source : String)
    (opts : List (String × Json) := []) : IO Json := do
  match ← (tool base (Json.mkObj (("content", toJson source) :: opts)) none).run with
  | .ok r => return r
  | .error e => throw <| IO.userError s!"transformation failed: {e.toJson}"

private def output (r : Json) : IO String := do
  let msgs ← IO.ofExcept (r.getObjVal? "lean_messages")
  let src ← IO.ofExcept (r.getObjValAs? String "content")
  let errs ← IO.ofExcept (msgs.getObjValAs? (Array String) "errors")
  unless errs.isEmpty do throw <| IO.userError s!"{errs}\n{src}"
  return src

def sourceTransforms (env : Environment) : IO Unit := do
  let base ← initBase env
  let header := "import Init\n"
  let macroDecl := "macro \"lemma\" n:ident bs:bracketedBinder* \":\" t:term \":=\" p:term : command =>\n" ++
    "  `(theorem $n $bs* : $t := $p)\n"
  let source := header ++ macroDecl ++ "namespace T\ndef untouched := 7\n" ++
    "theorem first : True := trivial\ntheorem second : True := first\nend T\n"
  let selected := [("names", toJson #["T.second"])]
  let asLemma ← output (← transform base theorem2lemma source selected)
  unless asLemma == source.replace "theorem second" "lemma second" do throw <| IO.userError asLemma
  let restored ← output (← transform base theorem2lemma source (("target", toJson "theorem") :: selected))
  unless restored == source do throw <| IO.userError restored

  let proof := header ++ "namespace T\naxiom given : True\nstructure Point where\n  n : Nat\n" ++
    "def data (n : Nat) := (n, true)\ntheorem proved : True := trivial\nend T\n"
  let replaced ← output (← transform base theorem2sorry proof [("theorems_only", toJson false)])
  let compiled ← process base {} (replaced ++ "example : Nat → Nat × Bool := T.data\nexample : T.Point := ⟨2⟩\n")
  for n in [`T.proved, `T.data] do
    let some value := (compiled.state.env.find? n).bind constValue? | throw <| IO.userError replaced
    unless value.hasSorry && !compiled.hasErrors do throw <| IO.userError s!"{n}: {replaced}"
  let selectedProof ← output (← transform base theorem2sorry proof [("names", toJson #["proved"])])
  unless selectedProof == proof.replace "proved : True := trivial" "proved : True := sorry" do
    throw <| IO.userError selectedProof

  let inferred := header ++ "theorem task (n : Nat) : n = n := by\n  have h := Eq.refl n\n  exact h\n"
  let typed := header ++ "theorem task : True := have h : True := trivial; h\n"
  for (src, expected) in [(inferred, inferred.replace ":= Eq.refl n" ": n = n := sorry"),
                          (typed, typed.replace ":= trivial;" ":= sorry;")] do
    let actual ← output (← transform base have2sorry src)
    unless actual == expected do throw <| IO.userError actual

def normalization (env : Environment) : IO Unit := do
  let base ← initBase env
  let source := "import Init\nnamespace A\ndef seven := 7\nend A\nopen A\ndef read := seven\n"
  let run (src : String) (passes : Array String) (failsafe := true) :=
    transform base normalize src [("normalizations", toJson passes), ("failsafe", toJson failsafe)]
  let failed ← run source #["remove_opens"] false
  let failedMsgs ← IO.ofExcept (failed.getObjVal? "lean_messages")
  unless !(← IO.ofExcept (failedMsgs.getObjValAs? (Array String) "errors")).isEmpty do
    throw <| IO.userError "removing open A should leave seven unresolved"
  let rolledBack ← run source #["remove_opens"]
  unless (← output rolledBack) == source && (← IO.ofExcept (rolledBack.getObjVal? "normalize_stats")) == Json.mkObj [] do
    throw <| IO.userError s!"failsafe lost the original source: {rolledBack}"
  let normalized ← run source #["remove_sections", "remove_opens", "expand_decl_names"]
  let repaired ← output normalized
  let expected := Json.mkObj [("remove_sections", toJson 2), ("remove_opens", toJson 1), ("expand_decl_names", toJson 1)]
  unless (← IO.ofExcept (normalized.getObjVal? "normalize_stats")) == expected do
    throw <| IO.userError s!"wrong pass counts: {normalized}"
  unless !(← process base {} (repaired ++ "example : read = 7 := rfl")).hasErrors do throw <| IO.userError repaired
  let docs := "import Init\n/-! Module -/\nopen Nat\nopen Nat\n/-- Claim -/\ntheorem yes : True := trivial\n"
  let docsResult ← run docs #["normalize_doc_comments", "normalize_module_comments", "remove_duplicates"]
  let docsExpected := docs.replace "/-!" "/-" |>.replace "/--" "/-" |>.replace "open Nat\nopen Nat" "open Nat"
  unless (← output docsResult) == docsExpected do throw <| IO.userError s!"{docsResult}"

  let notationSrc := "import Init\nnamespace Choice\nscoped notation \"SEVEN\" => (7 : Nat)\nend Choice\n" ++
    "open Choice\ndef a := SEVEN\ndef b := ( SEVEN )\n"
  let expanded ← run notationSrc #["remove_opens", "expand_scoped_notations", "expand_decl_names"]
  let expandedSrc ← output expanded
  let counts ← IO.ofExcept (expanded.getObjVal? "normalize_stats")
  unless (← IO.ofExcept (counts.getObjValAs? Nat "expand_scoped_notations")) == 2 &&
      !(← process base {} (expandedSrc ++ "example : a = 7 ∧ b = 7 := ⟨rfl, rfl⟩")).hasErrors do
    throw <| IO.userError s!"scoped notation lost its meaning: {expanded}"
  let scopedOpen := "import Init\nnamespace V\ndef x := 7\nend V\nopen V in def read := x\n"
  let split ← run scopedOpen #["split_open_in_commands"]
  unless (← output split) == scopedOpen.replace "open V in " "open V\n" do throw <| IO.userError s!"{split}"
  let invalid := Json.mkObj [("content", toJson source), ("normalizations", toJson #["typo"])]
  let .error (.user _) ← (normalize base invalid none).run | throw <| IO.userError "unrecognized pass accepted"
  let badTarget := Json.mkObj [("content", toJson source), ("target", toJson "def")]
  let .error (.user _) ← (theorem2lemma base badTarget none).run | throw <| IO.userError "invalid target accepted"

end Tests
