import EurekaEngine

open Lean EurekaEngine

namespace Tests

def toolDispatch (env : Environment) : IO Unit := do
  let catalog ← IO.ofExcept <| Json.parse (include_str "../../gateway/tools.json")
  let published := (objEntries (← IO.ofExcept catalog.getObj?)).toList.map Prod.fst
  let registered := Tools.table.map Prod.fst
  unless registered.mergeSort == published.mergeSort && published.all (Tools.find? · |>.isSome) do
    throw <| IO.userError s!"published tools {published} differ from the worker registry {registered}"
  unless (Tools.find? "missing").isNone do throw <| IO.userError "unknown tool resolved"
  let base : BaseEnv := { name := "core", headerText := "import Init", imports := #[{module := `Init}], env }
  let run (name : String) (args : Json) := do
    let some tool := Tools.find? name | throw <| IO.userError s!"missing tool {name}"
    (tool base args none).run
  let content := "import Init\r\ntheorem answer : True := trivial\r\n"
  let .ok checked ← run "check" (Json.mkObj [("content", content)]) | throw <| IO.userError "check failed"
  unless (← IO.ofExcept (checked.getObjValAs? Bool "okay")) && (← IO.ofExcept (checked.getObjValAs? String "content")) == content do
    throw <| IO.userError s!"check returned an unexpected response: {checked}"
  let .ok changed ← run "theorem2sorry" (Json.mkObj [("content", content)]) | throw <| IO.userError "transform failed"
  unless (← IO.ofExcept (changed.getObjValAs? String "content")) == content.replace "trivial" "sorry" do
    throw <| IO.userError s!"transform changed the original line endings: {changed}"
  let .ok merged ← run "merge" (Json.mkObj [("documents", toJson #["theorem result : True := trivial"])])
    | throw <| IO.userError "merge requires documents alone"
  let lines := (← IO.ofExcept (merged.getObjValAs? String "content")).splitOn "\n"
  unless lines.contains "theorem result : True := trivial" do
    throw <| IO.userError s!"merge lost its output: {merged}"
  let .error (.user message) ← run "check" (Json.mkObj [("content", toJson true)])
    | throw <| IO.userError "invalid content did not produce a user error"
  unless message == "invalid args: content: String expected" do throw <| IO.userError message

end Tests
