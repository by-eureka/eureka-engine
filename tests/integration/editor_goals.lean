import Lean.Data.Lsp

/-! Query the same end-of-line positions a Lean editor sends over LSP. -/

open Lean Lsp

def main (args : List String) : IO Unit := do
  let [lean, file] := args | throw (IO.userError "usage: editor_goals.lean LEAN FILE")
  let source ← IO.FS.readFile file
  let uri := System.Uri.pathToUri file
  let lines := (source.replace "\r\n" "\n").splitOn "\n"
  let output ← Ipc.runWith lean #["--server"] do
    Ipc.writeRequest ⟨0, "initialize", ({ capabilities := {} } : InitializeParams)⟩
    let _ ← Ipc.readResponseAs 0 InitializeResult
    Ipc.writeNotification ⟨"initialized", InitializedParams.mk⟩
    let doc : TextDocumentIdentifier := { uri }
    Ipc.writeNotification ⟨"textDocument/didOpen", {
      textDocument := { uri, languageId := "lean4", version := 1, text := source }
      : DidOpenTextDocumentParams }⟩
    let mut rows : Array Json := #[]
    for (line, index) in lines.zipIdx do
      -- LSP columns count UTF-16 code units, including two for supplementary characters.
      let character := line.foldl (fun count c => count + if c.toNat > 0xffff then 2 else 1) 0
      let id := index + 1
      Ipc.writeRequest ⟨id, "$/lean/plainGoal", {
        textDocument := doc, position := ⟨index, character⟩ : PlainGoalParams }⟩
      let response ← Ipc.readResponseAs id (Option PlainGoal)
      if let some goal := response.result then
        let text := if goal.goals.isEmpty then "no goals" else "\n".intercalate goal.goals.toList
        rows := rows.push (Json.mkObj [("line", toJson (index + 1)), ("proof_state", toJson text)])
    Ipc.writeNotification ⟨"textDocument/didClose", { textDocument := doc : DidCloseTextDocumentParams }⟩
    Ipc.shutdown (lines.length + 1)
    unless (← Ipc.waitForExit) == 0 do
      throw (IO.userError "Lean language server exited unsuccessfully")
    return rows
  IO.println (toJson output).compress
