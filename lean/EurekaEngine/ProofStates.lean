import EurekaEngine.Check

open Lean Elab

namespace EurekaEngine

/-! ## extract_proof_states -/

/-- Byte offsets of the end of each line (1-based line index in the result's position). -/
def lineEnds (src : String) : Array Nat := Id.run do
  let bytes := src.toUTF8
  let mut out := #[]
  for i in [:bytes.size] do
    if bytes[i]! == 10 then
      let endPos := if i > 0 && bytes[i - 1]! == 13 then i - 1 else i
      out := out.push endPos
  if bytes.size == 0 || bytes[bytes.size - 1]! != 10 then out := out.push bytes.size
  return out

private abbrev LineGoals := Std.HashMap Nat (List GoalsAtResult)

private def firstLineAt (ends : Array Nat) (offset : Nat) : Nat := Id.run do
  let mut low := 0
  let mut high := ends.size
  while low < high do
    let middle := (low + high) / 2
    if ends[middle]! < offset then low := middle + 1
    else high := middle
  return low

-- Results within each line are kept in reverse tree order while joining siblings.
private def appendLineGoals (earlier later : LineGoals) : LineGoals :=
  if earlier.isEmpty then later else
    later.fold (fun rows index goals => rows.insert index (goals ++ rows.getD index [])) earlier

private partial def lastNestedTacticTail (start stop : RawPos) (tree : InfoTree) : Nat :=
  match tree with
  | .node info@(.ofTacticInfo tactic) children =>
    if let `(by $_) := tactic.stx then 0 else
      let tail := match info.pos?, info.tailPos? with
        | some pos, some tail => if pos != start || tail != stop then tail.idx else 0
        | _, _ => 0
      children.foldl (fun latest child => max latest (lastNestedTacticTail start stop child)) tail
  | .node (.ofMacroExpansionInfo _) children =>
    children.foldl (fun latest child => max latest (lastNestedTacticTail start stop child)) 0
  | _ => 0

-- Batch the bottom-up choice made by `InfoTree.goalsAt?` across the line ends.
private def goalsByLine (fm : FileMap) (ends : Array Nat) (cmd : CmdInfo)
    (cancelTk? : Option IO.CancelToken) : IO (Option (Array LineGoals)) := do
  let sourceEnd := fm.source.utf8ByteSize
  let mut trees : Array LineGoals := #[]
  for tree in cmd.trees do
    let found? ← tree.visitM (postNode := fun ctx info children subtrees => do
      checkCancellation cancelTk?
      let mut rows : LineGoals := {}
      for subtree? in subtrees do
        let some subtree := subtree? | continue
        let some goals := subtree | return none
        rows := appendLineGoals rows goals
      let .ofTacticInfo tactic := info | return some rows
      let stx := tactic.stx
      -- Lean versions differ on indentation after an empty `by`.
      if stx.getNumArgs == 2 && stx[0].isToken "by" &&
          stx[1].getNumArgs == 1 && stx[1][0].isMissing then return none
      let (some start, some stop) := (info.pos?, info.tailPos?) | return some rows
      let trailing := stop.idx + stx.getTrailingSize
      let begin := firstLineAt ends start.idx
      let endLine := if trailing == sourceEnd then ends.size else firstLineAt ends (max (stop.idx + 1) trailing)
      let column := (fm.toPosition start).column
      let mut lastNested := none
      for index in [begin:endLine] do
        checkCancellation cancelTk?
        let hover := RawPos.ofIdx ends[index]!
        let nested := rows.getD index []
        if !nested.isEmpty && (hover < stop || !nested.all (·.indented)) then continue
        if lastNested.isNone then
          lastNested := some <| children.foldl (fun latest child =>
            max latest (lastNestedTacticTail start stop child)) 0
        let goals : GoalsAtResult := {
          ctxInfo := ctx
          tacticInfo := tactic
          useAfter := hover > start && hover.idx ≥ lastNested.getD 0
          indented := column > (fm.toPosition hover).column
          priority := if hover.idx == trailing then 0 else 1
        }
        rows := rows.insert index [goals]
      return some rows)
    if let some found := found? then
      let some rows := found | return none
      trees := trees.push rows
  return some trees

private def indexedLineGoals (trees : Array LineGoals) (index : Nat) : List GoalsAtResult :=
  -- Lean resolves priority separately inside each info tree.
  trees.toList.flatMap fun rows =>
    let goals := rows.getD index []
    let priority := goals.foldl (fun maxPriority goal => max maxPriority goal.priority) 0
    (goals.filter (·.priority == priority)).reverse

private def renderLineGoals (results : List GoalsAtResult) (opts : Options)
    (cancelTk? : Option IO.CancelToken) : IO String := do
  let mut blocks := []
  for result in results do
    checkCancellation cancelTk?
    let goals := if result.useAfter then result.tacticInfo.goalsAfter else result.tacticInfo.goalsBefore
    if goals.isEmpty then continue
    let mctx := if result.useAfter then result.tacticInfo.mctxAfter else result.tacticInfo.mctxBefore
    blocks := (← ppGoals { result.ctxInfo with mctx } goals opts) :: blocks
  return if blocks.isEmpty then "no goals" else "\n".intercalate blocks.reverse

def extractProofStates : Tool := fun base args cancelTk? => do
  let t0 ← tryIO nowMs
  let content ← Args.str args "content"
  let common ← CommonArgs.parse args
  let p ← runProcess base (common.toConfig cancelTk?) content common.timeoutSeconds
  tryLeanIO common.timeoutSeconds do
    let fm := p.inputCtx.fileMap
    let ends := lineEnds p.content
    let cap := 10000000
    let printOptions := common.ppOptions
    let mut states : Array Json := #[]
    let mut total := 0
    let mut truncated := false
    let mut tool : Msgs := {}
    let mut cmdIndex := 0
    let mut indexed := false
    let mut commandGoals : Option (Array LineGoals) := none
    for i in [:ends.size] do
      checkCancellation cancelTk?
      let line := i + 1
      let hover : RawPos := RawPos.ofIdx ends[i]!
      while true do
        let some next := p.cmds[cmdIndex + 1]? | break
        if hover.idx < next.startPos.idx then break
        cmdIndex := cmdIndex + 1
        indexed := false
      let some cmd := p.cmds[cmdIndex]? | break
      -- The editor can show goals throughout whitespace and comments after the last tactic.
      let stop := (cmd.stx.getTrailingTailPos?.getD cmd.endPos).idx
      if hover.idx < cmd.startPos.idx || hover.idx > stop then continue
      if !indexed then
        commandGoals ← goalsByLine fm ends cmd cancelTk?
        indexed := true
      let results : List GoalsAtResult := match commandGoals with
        | some trees => indexedLineGoals trees i
        | none => cmd.trees.toList.flatMap (·.goalsAt? fm hover)
      if results.isEmpty then continue
      let text ← renderLineGoals results printOptions cancelTk?
      if total + text.length > cap then
        truncated := true
        tool := tool.warning s!"proof_states truncated at line {line}: the 10,000,000-character cap was reached"
        break
      total := total + text.length
      states := states.push (Json.mkObj [("line", line), ("proof_state", text)])
    checkCancellation cancelTk?
    let fields ← baseResponse p tool t0 #[("parse_ms", p.elabMs)] cancelTk?
    return Json.mkObj <| fields.toList ++ [("proof_states", Json.arr states), ("truncated", truncated)]

end EurekaEngine
