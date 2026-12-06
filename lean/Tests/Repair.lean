import EurekaEngine.Repair

open Lean EurekaEngine

namespace Tests

private def repaired (label source expected : String) (edit? : Option Edit) : IO Unit := do
  let some edit := edit? | throw <| IO.userError s!"{label}: missing edit"
  let actual := applyEdits source #[edit]
  unless actual == expected do throw <| IO.userError s!"{label}: got {repr actual}, expected {repr expected}"

def repairEdits (env : Environment) : IO Unit := do
  for (label, source, appended, truncated, onlySkip) in [
      ("inline", "by trace_state; trivial", "by trace_state; trivial; done", "by trace_state", "by skip"),
      ("multiline", "by\n  trace_state\n  trivial", "by\n  trace_state\n  trivial\n  done", "by\n  trace_state", "by\n  skip"),
      ("braces", "by { trace_state; trivial }", "by { trace_state; trivial; done }", "by { trace_state }", "by { skip }")] do
    let proof ← IO.ofExcept (Parser.runParserCategory env `term source)
    let some seq := proof.getArgs.find? isTacticSeq | throw <| IO.userError "missing tactic sequence"
    let #[first, last] := seqTactics seq | throw <| IO.userError "expected two tactics"
    repaired label source appended (appendTacticEdit source proof "done")
    repaired label source truncated (truncateSeqEdit source seq last)
    repaired label source onlySkip (truncateSeqEdit source seq first)
  let source := "by\n  skip\n  trivial"
  let proof ← IO.ofExcept (Parser.runParserCategory env `term source)
  let some seq := proof.getArgs.find? isTacticSeq | throw <| IO.userError "missing multiline sequence"
  let #[first, _] := seqTactics seq | throw <| IO.userError "expected two lines"
  repaired "delete whole tactic line" source "by\n  trivial" (deleteTacticEdit source first)

def returnedLineEndings : IO Unit := do
  for (original, output, expected) in [
      ("a\nb", "a\nc\n", "a\nc\n"), ("a\rb", "a\rb\n", "a\rb\n"),
      ("α\r\nβ", "α\nβ", "α\r\nβ"), ("a\r\nb", "a\nb\n", "a\r\nb\r\n"),
      ("a\r\nb\r\n", "new header\nb\n", "new header\r\nb\r\n"),
      ("a\r\nb\nc", "a\nb\nc\n", "a\r\nb\nc\n"),
      ("a\nb\r\nc", "a\nb\nc\n", "a\nb\r\nc\r\n"),
      ("a\r\nb\nc", "a\nb\nc", "a\r\nb\nc"),
      ("a\r\nb\nc", "a\nx\nc\n", "a\r\nx\nc\n"),
      ("a\r\nb\nc\r\nd\n", "a\nx\nb\nd\n", "a\r\nx\r\nb\nd\n"),
      ("a\r\nb\nc", "a", "a")] do
    let actual := sourceLineEndings original output
    unless actual == expected do throw <| IO.userError s!"line endings: {repr actual} != {repr expected}"

private def repairBase (env : Environment) : BaseEnv :=
  { name := "core", headerText := "import Init", imports := #[{ module := `Init }], env }

def proofHoles (env : Environment) : IO Unit := do
  let src := "import Init\ntheorem firstHole : True := sorry\ntheorem secondHole : True := sorry\ndef functionHole : True → True := sorry"
  let p ← process (repairBase env) {} src
  let value (name : Name) : IO Expr := do
    let some e := (p.state.env.find? name).bind constValue? | throw <| IO.userError s!"missing hole fixture {name}"
    return e
  let a ← value `firstHole
  let b ← value `secondHole
  let f ← value `functionHole
  let (synthetic, plain) ← runMetaIn env {} do
    return (← Meta.mkSorry (mkConst ``True) true, ← Meta.mkSorry (mkConst ``True) false)
  let x := mkConst ``True.intro
  for (label, exprs, expected) in [
      ("complete", #[x], 0), ("compiler recovery", #[synthetic], 0),
      ("unlabeled", #[plain, plain], 1), ("two same-typed goals", #[a, b], 2),
      ("shared and applied holes", #[f, mkApp f x, a, a], 2),
      ("a hole applied to another hole", #[mkApp f a], 2)] do
    let actual := countProofHoles exprs
    unless actual == expected do throw <| IO.userError s!"{label}: expected {expected} holes, got {actual}"

def repairDecisions (env : Environment) : IO Unit := do
  let base := repairBase env
  let header := "import Init\nnamespace Ω\ntheorem pair : True ∧ True := "
  let tailText := "\nend Ω\n"
  let source := header ++ "⟨sorry, sorry⟩" ++ tailText
  let (p, decls, status) ← measure base {} source `Ω.pair
  let some health := status | throw <| IO.userError "pair missing"
  unless health.sorries == 2 && health.errors == 0 && !health.clean do
    throw <| IO.userError s!"two holes: {repr health}"
  let some d := findDecl decls `Ω.pair | throw <| IO.userError "pair disappeared"
  let state : RepairState := { content := p.content, p, decls }
  let start := (header ++ "⟨").utf8ByteSize
  let replaceFirst (text : String) : Edit := ⟨start, start + "sorry".utf8ByteSize, text⟩
  let better (a b : DeclHealth) := b.errors ≤ a.errors && b.sorries < a.sorries
  let some accepted ← tryEdit state base {} d (replaceFirst "True.intro") better
    | throw <| IO.userError "repair of the first independent hole was discarded"
  unless accepted.content == header ++ "⟨True.intro, sorry⟩" ++ tailText do throw <| IO.userError "wrong edited source"
  let some changed := findDecl accepted.decls `Ω.pair | throw <| IO.userError "edited declaration missing"
  unless (declHealth accepted.p changed).sorries == 1 do throw <| IO.userError "expected one remaining hole"
  for edit in [replaceFirst "sorry", replaceFirst "false", ⟨0, source.utf8ByteSize, "import Init\n"⟩] do
    if (← tryEdit state base {} d edit better).isSome then throw <| IO.userError s!"accepted edit: {repr edit}"

  let (pending, ds, _) ← measure base {} (header ++ "by constructor" ++ tailText) `Ω.pair
  let some openDecl := findDecl ds `Ω.pair | throw <| IO.userError "missing unfinished declaration"
  let blocks ← openGoalBlocks pending openDecl
  unless blocks.size == 1 && blocks[0]!.2 == 2 do throw <| IO.userError "expected a block with two open goals"
  unless (← openGoalBlocks p d).isEmpty do throw <| IO.userError "explicit holes were counted as open blocks"

def repairPasses (env : Environment) : IO Unit := do
  let base := repairBase env
  let src := "import Init\nset_option fakeDemo true\nset_option bogusDemo true in\n" ++
    "theorem extra : True := by\n  trivial\n  rfl\ntheorem openPair : True ∧ True := by constructor\n" ++
    "theorem untouched : True := sorry\n"
  let p ← process base {} src
  let original : RepairState := { content := p.content, p, decls := ← collectDecls p }
  let passes := #["apply_terminal_tactics", "remove_extraneous_tactics", "insert_sorries", "remove_unknown_options"]
  let result ← runRepairs base {} original #[`extra, `openPair] passes #["skip", "trivial"]
  let expected := "import Init\ntheorem extra : True := by\n  trivial\n" ++
    "theorem openPair : True ∧ True := by constructor; all_goals trivial\ntheorem untouched : True := sorry\n"
  unless result.content == expected && result.tool.errors.isEmpty && !result.p.hasErrors do
    throw <| IO.userError s!"repair passes returned {repr result.content}, {result.tool.errors}"
  for (k, n) in result.stats do
    let count := if k == "remove_unknown_options" then 2 else if passes.contains k then 1 else 0
    unless n == count do throw <| IO.userError s!"{k}: expected {count}, got {n}"
  let again ← runRepairs base {} {result with stats := repairs.map (·, 0)} #[`extra, `openPair] passes #["trivial"]
  unless again.content == expected && again.stats.all (·.2 == 0) do throw <| IO.userError "repeated repair changed a finished selection"

def simplifyBinders (env : Environment) : IO Unit := do
  let base := repairBase env
  let header := "import Init\nset_option linter.unusedVariables true\n"
  let decl := "theorem keep (left stable right : Nat) : True := trivial\n"
  let call := "theorem useIt : True := keep 1 (stable := 2) 3\n"
  for (tailText, expectedErrors) in [("", false), ("#check unknownExistingName\n", true)] do
    let source := header ++ decl ++ call ++ tailText
    let expected := header ++ decl.replace "left stable right" "_ stable _" ++ call ++ tailText
    let args := Json.mkObj [("content", toJson source), ("names", toJson #["keep"]),
      ("simplifications", toJson #["rename_unused_vars"])]
    let .ok r ← (simplifyTheorems base args none).run | throw <| IO.userError "simplifier failed"
    let text ← IO.ofExcept (r.getObjValAs? String "content")
    let stats ← IO.ofExcept (r.getObjVal? "simplification_stats")
    let count ← IO.ofExcept (stats.getObjValAs? Nat "rename_unused_vars")
    let compiled ← process base {} text
    let some value := (compiled.state.env.find? `useIt).bind constValue? | throw <| IO.userError "caller missing"
    unless text == expected && count == 2 && !value.hasSorry && compiled.hasErrors == expectedErrors do
      throw <| IO.userError s!"unexpected simplification: {r}"

end Tests
