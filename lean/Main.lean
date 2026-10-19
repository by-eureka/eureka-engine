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
import Lean
import EurekaEngine

open Lean EurekaEngine

/-- Worker command line: `--imports TEXT` (newline-separated import lines) and `--name NAME`. -/
structure WorkerArgs where
  headerText : String := "import Mathlib"
  name : String := "lean"

partial def parseArgs : List String → WorkerArgs → WorkerArgs
  | "--imports" :: v :: rest, a => parseArgs rest { a with headerText := v.replace "\\n" "\n" }
  | "--name" :: v :: rest, a => parseArgs rest { a with name := v }
  | _ :: rest, a => parseArgs rest a
  | [], a => a

/-- The current request's deadline (monotonic ms) and cancel token. -/
initialize watchdog : IO.Ref (Option (Nat × IO.CancelToken)) ← IO.mkRef none

def respond (out : IO.FS.Stream) (id : Json) (result : Json) : IO Unit := do
  out.putStrLn (Json.mkObj [("id", id), ("result", result)]).compress
  out.flush

/-- Handle one request line. -/
def handle (base : BaseEnv) (line : String) (out : IO.FS.Stream) : IO Unit := do
  let req ← match Json.parse line with
    | .ok j => pure j
    | .error e =>
      respond out .null (Fatal.toJson (.user s!"invalid request JSON: {e}"))
      return
  let id := (req.getObjVal? "id").toOption.getD .null
  let tool := match req.getObjVal? "tool" with
    | .ok (.str t) => t
    | _ => ""
  let args := (req.getObjVal? "args").toOption.getD (Json.mkObj [])
  let timeout := match args.getObjVal? "timeout_seconds" with
    | .ok (.num n) => n.toFloat
    | _ => 120.0
  let tk ← IO.CancelToken.new
  -- The watchdog thread sets the cancel token at the deadline; elaboration checks it at every
  -- heartbeat check.
  let ms := (timeout * 1000).toUInt64.toNat
  watchdog.set (some ((← IO.monoMsNow) + ms, tk))
  let result ← match Tools.find? tool with
    | none => pure (Fatal.toJson (.user s!"Unknown tool: {tool}"))
    | some run =>
      match ← (run base args (some tk)).run.toBaseIO with
      | .ok (.ok j) => pure j
      | .ok (.error f) => pure (Fatal.toJson f)
      | .error e => pure (Fatal.toJson (.internal (toString e)))
  watchdog.set none
  respond out id result

/-- Poll the deadline every 50 ms and fire the cancel token when it passes. -/
partial def runWatchdog : IO Unit := do
  repeat
    IO.sleep 50
    if let some (deadline, tk) ← watchdog.get then
      if (← IO.monoMsNow) ≥ deadline then
        tk.set
        watchdog.set none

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
  if (← IO.getEnv "ENGINE_TRACE").isSome then
    let (_, _, _) ← Parser.parseHeader (Parser.mkInputContext "import Init\n" "<probe>")
    trace "main: parseHeader after importModules ok"
  let base : BaseEnv := { name := wargs.name, headerText, imports, env }
  let t1 ← IO.monoMsNow
  out.putStrLn (Json.mkObj [("event", "ready"), ("environment", wargs.name),
    ("imports", toJson (imports.map (toString ·.module))), ("import_ms", t1 - t0)]).compress
  out.flush
  let _ ← IO.asTask (prio := .dedicated) runWatchdog
  if (← IO.getEnv "ENGINE_TRACE").isSome then
    IO.sleep 200
    let (_, _, _) ← Parser.parseHeader (Parser.mkInputContext "import Init\n" "<probe>")
    trace "main: parseHeader after watchdog start ok"
  repeat
    let line ← stdin.getLine
    if line.isEmpty then
      -- Stdin closed: leave at once rather than waiting for the watchdog thread.
      IO.Process.exit 0
    let line := rtrim line
    if line.isEmpty then continue
    try
      handle base line out
    catch e =>
      respond out .null (Fatal.toJson (.internal s!"worker failure: {e}"))
  return 0
