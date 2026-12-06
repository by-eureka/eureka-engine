import EurekaEngine.Worker

open Lean EurekaEngine

namespace Tests

def workerRequests (base : BaseEnv) : IO Unit := do
  let defaults := Worker.parseArgs [] {}
  unless defaults.name == "lean" && defaults.headerText == "import Mathlib" do
    throw <| IO.userError "worker CLI defaults changed"
  let flags := ["--name", "old", "--imports", "import Init\\nimport Lean", "--unknown", "--name", "core", "--imports"]
  let parsed := Worker.parseArgs flags {}
  unless parsed.name == "core" && parsed.headerText == "import Init\nimport Lean" do
    throw <| IO.userError "worker CLI lost the last complete flag or escaped newline"

  let buffer ← IO.mkRef ({} : IO.FS.Stream.Buffer)
  let out := IO.FS.Stream.ofBuffer buffer
  let request (id : Json) (tool : Json) (options : List (String × Json)) :=
    (Json.mkObj [("id", id), ("tool", tool), ("args", Json.mkObj (("timeout_seconds", toJson 2) :: options))]).compress
  let src := "import Init\ntheorem proof : True := trivial\n"
  for line in ["{", request (toJson 0) Json.null [], request (toJson "bad") "check" [("content", toJson 7)],
               request (toJson "next") "check" [("content", src)]] do
    Worker.handle base line out
  let some text := String.fromUTF8? (← buffer.get).data | throw <| IO.userError "non-UTF-8 worker output"
  let [broken, unknown, invalid, checked, ""] := text.splitOn "\n" | throw <| IO.userError text
  let broken ← IO.ofExcept (Json.parse broken)
  let brokenId ← IO.ofExcept (broken.getObjVal? "id")
  let result ← IO.ofExcept (broken.getObjVal? "result")
  unless brokenId == .null && (← IO.ofExcept (result.getObjValAs? String "user_error")).startsWith "invalid request JSON" do
    throw <| IO.userError s!"wrong error for malformed JSON: {broken}"
  for (line, id, msg) in [(unknown, toJson 0, "Unknown tool: "), (invalid, toJson "bad", "invalid args: content: String expected")] do
    let row ← IO.ofExcept (Json.parse line)
    unless row == Json.mkObj [("id", id), ("result", Json.mkObj [("user_error", msg)])] do
      throw <| IO.userError line
  let row ← IO.ofExcept (Json.parse checked)
  let result ← IO.ofExcept (row.getObjVal? "result")
  unless (← IO.ofExcept (row.getObjValAs? String "id")) == "next" &&
      (← IO.ofExcept (result.getObjValAs? Bool "okay")) && (← IO.ofExcept (result.getObjValAs? String "content")) == src &&
      (← IO.ofExcept (result.getObjValAs? (Array String) "failed_declarations")).isEmpty do
    throw <| IO.userError checked

end Tests
