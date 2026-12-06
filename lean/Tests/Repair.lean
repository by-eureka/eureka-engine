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
end Tests
