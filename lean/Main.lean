/-
Eureka Engine worker.

Imports the environment once, then answers JSON requests line by line on stdin:

    {"id": "…", "tool": "check", "args": {...}}

with one JSON line per response on stdout:

    {"id": "…", "result": {...}}

`result` is the tool's response body, or the fatal-error envelope
(`user_error` / `internal_error` / `error` + `error_type`). A `{"event": "ready", …}`
line is printed once the environment is loaded.
-/
import EurekaEngine.Worker

open Lean EurekaEngine EurekaEngine.Worker

def main (argv : List String) : IO UInt32 := do
  let wargs := parseArgs argv {}
  let headerText := (← IO.getEnv "ENGINE_IMPORTS").map (·.replace "\\n" "\n") |>.getD wargs.headerText
  let out ← IO.getStdout
  let stdin ← IO.getStdin
  Lean.initSearchPath (← Lean.findSysroot)
  unsafe Lean.enableInitializersExecution
  let t0 ← IO.monoMsNow
  let ictx := Parser.mkInputContext (headerText ++ "\n") "<header>"
  let (header, _, msgs) ← Parser.parseHeader ictx
  for m in allMessages msgs do
    IO.eprintln (← m.toString)
  let imports := Elab.headerToImports header
  let env ← importModulesCompat imports {}
  let base : BaseEnv := { name := wargs.name, headerText, imports, env }
  let t1 ← IO.monoMsNow
  out.putStrLn (Json.mkObj [("event", "ready"), ("environment", wargs.name),
    ("imports", toJson (imports.map (toString ·.module))), ("import_ms", t1 - t0)]).compress
  out.flush
  repeat
    let line ← stdin.getLine
    if line.isEmpty then
      -- Stdin closed: leave at once rather than waiting for sleeping deadline threads.
      IO.Process.exit 0
    let line := rtrim line
    if line.isEmpty then continue
    try
      handle base line out
    catch e =>
      respond out .null (Fatal.toJson (.internal s!"worker failure: {e}"))
  return 0
