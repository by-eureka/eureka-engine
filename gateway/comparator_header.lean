import Lean

open Lean

/-- Replace parsed imports with the template's Mathlib import and retain the rest of the source. -/
def sourceWithMathlib (source : String) : IO String := do
  let input := Parser.mkInputContext source "<comparator>"
  let (header, state, messages) ← Parser.parseHeader input
  for message in messages.toList do
    if message.severity == .error then
      throw <| IO.userError (← message.data.toString)
  let `(Parser.Module.header| $[module]? $[prelude]? $imports*) := header
    | throw <| IO.userError "could not read the Lean import header"
  let bytes := input.fileMap.source.toUTF8
  let start := (imports[0]?.bind (·.raw.getPos?)).getD state.pos
  let mut output := String.fromUTF8! (bytes.extract 0 start.1) ++ "import Mathlib\n"
  let mut position := start
  for imp in imports do
    let (some begin, some stop) := (imp.raw.getPos?, imp.raw.getTailPos?)
      | throw <| IO.userError "could not locate a Lean import"
    output := output ++ String.fromUTF8! (bytes.extract position.1 begin.1)
    position := stop
  return output ++ String.fromUTF8! (bytes.extract position.1 bytes.size)

def main : IO Unit := do
  let input ← (← IO.getStdin).getLine
  let sources ← IO.ofExcept (Json.parse input >>= fromJson? (α := Array String))
  let documents ← sources.mapM sourceWithMathlib
  IO.println (toJson documents).compress
