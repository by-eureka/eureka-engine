/-
Eureka Engine: the `check` tool, and the request plumbing shared by every tool.
-/
import Lean
import EurekaEngine.Compat
import EurekaEngine.Util
import EurekaEngine.Frontend
import EurekaEngine.ElaboratedDecls

open Lean Elab

namespace EurekaEngine

/-- A tool: takes the base environment, the request arguments and a cancel token. -/
abbrev Tool := BaseEnv → Json → Option IO.CancelToken → EngineM Json

/-- The arguments every tool accepts. -/
structure CommonArgs where
  mathlibOptions : Bool
  runEnvLinters : Bool
  globalOptions : Options
  ignoreImports : Bool
  timeoutSeconds : Float
  delabOptions : Options
  verbosity : Nat
deriving Inhabited

def CommonArgs.parse (args : Json) : EngineM CommonArgs := do
  return {
    mathlibOptions := ← Args.bool args "mathlib_options" false
    runEnvLinters := ← Args.bool args "run_env_linters" false
    globalOptions := ← Args.options args "global_options"
    ignoreImports := ← Args.bool args "ignore_imports" true
    timeoutSeconds := ← Args.float args "timeout_seconds" 120
    delabOptions := ← Args.options args "delab_options" (onlyPP := true)
    verbosity := ← Args.nat args "verbosity" 0 }

def CommonArgs.toConfig (c : CommonArgs) (cancelTk? : Option IO.CancelToken) : ProcessConfig :=
  { ignoreImports := c.ignoreImports, mathlibOptions := c.mathlibOptions
    runEnvLinters := c.runEnvLinters, globalOptions := c.globalOptions, cancelTk? }

/-- Pretty-printer options for the tools that print Lean terms: the `verbosity` preset with
`delab_options` on top. -/
def CommonArgs.ppOptions (c : CommonArgs) : Options := Id.run do
  let mut o : Options := {}
  if c.verbosity ≥ 1 then
    o := o.setBool `pp.funBinderTypes true
    o := o.setBool `pp.piBinderTypes true
    o := o.setBool `pp.coercions.types true
    o := o.setBool `pp.numericTypes true
    o := o.setBool `pp.natLit true
    o := o.setBool `pp.fieldNotation false
    o := o.setBool `pp.unicode.fun true
  if c.verbosity ≥ 2 then
    o := o.setBool `pp.explicit true
    o := o.setBool `pp.universes true
    o := o.setBool `pp.fullNames true
  return mergeOptions o c.delabOptions

/-- Keep non-default literal types when writing an elaborated expression as Lean source. -/
def annotateNumeralTypes (type : Expr) : Expr :=
  type.replace fun e =>
    if e.isAppOfArity ``OfNat.ofNat 3 && !(e.getArg! 0).isConstOf ``Nat then
      some <| mkMData (KVMap.empty.setBool `pp.numericTypes true) e
    else if e.isAppOfArity ``OfScientific.ofScientific 5 && !(e.getArg! 0).isConstOf ``Float then
      -- The scientific literal printer ignores pp.numericTypes. Show the
      -- elaborated application, which carries the type as its first argument.
      some <| mkMData (KVMap.empty.setBool `pp.explicit true) e
    else none

/-- Return print options when instance synthesis would change a hidden argument. -/
def changedInstanceAnalysis? (e : Expr) : MetaM (Option PrettyPrinter.Delaborator.OptionsPerPos) := do
  let analyze (check : Bool) := withOptions (·.setBool `pp.analyze.checkInstances check) <|
    PrettyPrinter.Delaborator.topDownAnalyze e
  let unchecked ← analyze false
  let hidden := Std.HashSet.ofList <| unchecked.toList.filterMap fun (pos, options) =>
    if options.getBool `pp.analysis.skip false then some pos.asNat else none
  let checked ← analyze true
  if checked.toList.any (fun (pos, options) =>
      hidden.contains pos.asNat && options.getBool `pp.analysis.namedArg false) then
    return some checked
  return none

/-- Pretty-print an expression in an environment at the root scope. -/
def ppIn (env : Environment) (opts : Options) (e : Expr) : IO String :=
  runMetaIn env opts do
    let e := annotateNumeralTypes e
    unless opts.contains `pp.analyze || opts.contains `pp.analyze.checkInstances do
      if let some analysis ← changedInstanceAnalysis? e then
        return (← PrettyPrinter.ppExprWithInfos e analysis).fmt.pretty
    return (← Meta.ppExpr e).pretty

def Selection.parse (args : Json) (theoremsOnlyDefault : Bool := true) : EngineM Selection := do
  return {
    names? := ← Args.strList? args "names"
    indices? := ← Args.intList? args "indices"
    theoremsOnly := ← Args.bool args "theorems_only" theoremsOnlyDefault }

/-- Render a deadline to the nearest millisecond, keeping at least one decimal place. -/
def formatSeconds (t : Float) : String := Id.run do
  let millis := (t * 1000).round.toUInt64.toNat
  let whole := millis / 1000
  let remainder := millis % 1000
  let tenths := remainder / 100
  let hundredths := remainder / 10 % 10
  let thousandths := remainder % 10
  if thousandths != 0 then return s!"{whole}.{tenths}{hundredths}{thousandths}"
  if hundredths != 0 then return s!"{whole}.{tenths}{hundredths}"
  return s!"{whole}.{tenths}"

/-- The timeout result shared by the frontend and both worker modes. -/
def deadlineError (seconds : Float) : Fatal :=
  .runtime s!"lean worker timeout after {formatSeconds seconds}s" (some "LeanTimeout")

/-- Run a Lean action, converting cancellation into the API's timeout error. -/
def tryLeanIO (timeoutSeconds : Float) (action : IO α) : EngineM α := do
  match ← action.toBaseIO with
  | .ok result => return result
  | .error e =>
    if toString e == timeoutMarker then
      throw (deadlineError timeoutSeconds)
    else
      internalError (toString e)

/-- Run the frontend, converting cancellation into the API's timeout error. -/
def runProcess (base : BaseEnv) (cfg : ProcessConfig) (content : String)
    (timeoutSeconds : Float) : EngineM Processed :=
  tryLeanIO timeoutSeconds (process base cfg content)

/-- Lean's instance name generator uses the stem `inst`. Extraction can also report a
source-position name when there is no elaborated constant. -/
private def couldBeReportedInstanceName : Name → Bool
  | .str ns stem => stem.startsWith "inst" || (ns.isAnonymous && stem.startsWith "_decl_")
  | _ => false

def Selection.requestsReportedInstances (sel : Selection) : Bool :=
  !sel.theoremsOnly && sel.names?.any (fun names => names.any (couldBeReportedInstanceName ·.toName))

/-- Pre-scan the declarations to decide which theorem bodies to elaborate. Extraction can
finish matching instance names after the same elaboration pass has generated them. -/
def prepareSelection (base : BaseEnv) (cfg : ProcessConfig) (content : String) (sel : Selection)
    (timeoutSeconds : Float) (allowReportedInstances : Bool := false) : EngineM PreparedSelection := do
  if !sel.isActive then return { config := cfg }
  let decls ← tryLeanIO timeoutSeconds (scanDecls base cfg content)
  let pending := allowReportedInstances && sel.requestsReportedInstances && decls.any (·.1.isAnonymousInstance)
  match resolveSelection sel decls (deferName := fun name => pending && couldBeReportedInstanceName name) with
  | .error e => userError e
  | .ok selected =>
    let skip (_ : Name) (decl : Syntax) :=
      decl.getPos?.any (!selected.includesStart ·)
    return {
      config := { cfg with skipProofs := .some skip }
      selected? := some selected
      scanned? := if pending then some decls else none }

/-- The messages common to every response. -/
def baseResponse (p : Processed) (toolMsgs : Msgs) (timings : Array (String × Json)) : IO (Array (String × Json)) := do
  let lean ← p.leanMessages
  let mut tool := toolMsgs
  if p.headerSubstituted then
    tool := tool.info "The imports did not match the environment's default header; the default header was substituted (ignore_imports=true)"
  let content := if p.content.endsWith "\n" then p.content else p.content ++ "\n"
  return [("content", Json.str content), ("lean_messages", toJson lean), ("tool_messages", toJson tool),
    ("timings", Json.mkObj timings.toList)].toArray

/-- Filter messages from skipped proofs and provisional proofs excluded by the final selection. -/
def restrictToSelection (p : Processed) (only? : Option ResolvedSelection)
    (provisional? : Option ResolvedSelection := none) : Processed :=
  match only? with
  | none => p
  | some only =>
    let fm := p.inputCtx.fileMap
    { p with cmds := p.cmds.map fun c =>
        -- Custom syntax can change command boundaries after the parse-only scan.
        let decls := declsInCommand c.index c.stx
        if c.skipped && !decls.any (only.includes ·) then { c with messages := #[] }
        else if !c.skipped && !provisional?.any (fun selected => decls.any (selected.includes ·)) then c
        else
          let unselected := decls.filter (!only.includes ·)
          let provisionalProofs := unselected.filter fun d => d.isTheorem && provisional?.any (·.includes d)
          { c with messages := c.messages.filter fun m =>
              let pos := fm.ofPosition m.pos
              if m.severity == .error then
                !provisionalProofs.any (proofContains · pos)
              else !unselected.any (·.containsPos pos) } }
where
  proofContains (decl : SynDecl) (pos : RawPos) : Bool :=
    (do
      let body ← decl.body?
      let start ← body.getPos?
      let stop ← body.getTailPos?
      return start.idx ≤ pos.idx && pos.idx ≤ stop.idx).getD false

/-! ## check -/

def check (base : BaseEnv) (args : Json) (cancelTk? : Option IO.CancelToken) : EngineM Json := do
  let t0 ← tryIO nowMs
  let content ← Args.str args "content"
  let common ← CommonArgs.parse args
  let sel ← Selection.parse args
  let cfg := common.toConfig cancelTk?
  tryIO (trace "check: args parsed")
  let selection ← prepareSelection base cfg content sel common.timeoutSeconds (allowReportedInstances := true)
  tryIO (trace "check: selection applied")
  let p ← runProcess base selection.config content common.timeoutSeconds
  tryIO (trace "check: processed")
  let reported ← if selection.scanned?.isSome then tryIO (collectDecls p) else pure #[]
  let only? ← selection.resolve sel reported
  let provisional? := selection.scanned?.bind fun _ => selection.selected?
  let p := restrictToSelection p only? provisional?
  let decls ← tryIO (if only?.isNone then collectElaboratedDecls p else collectDecls p)
  tryIO (trace "check: decls collected")
  let decls := match only? with
    | some only => decls.filter (only.includes ·.syn)
    | none => decls
  let reports ← tryIO (reportDecls p decls)
  tryIO (trace "check: decls reported")
  let mut tool : Msgs := {}
  for w in validationMessages reports do
    tool := tool.warning w
  if usesOpenPrivate p then
    tool := tool.warning "Candidate uses banned 'open private' command"
  let visible : RawPos → Bool := match only? with
    | none => fun _ => true
    | some _ => fun pos => decls.any (·.syn.containsPos pos)
  let onlyCmds := only?.map fun _ =>
    decls.foldl (fun (cmds : Std.HashSet Nat) d => cmds.insert d.cmd.index) {}
  for i in ← tryIO (goalInfos p onlyCmds visible) do
    tool := tool.info i
  let failed := reports.filter (·.failed) |>.map (toString ·.decl.userName)
  let failed := if usesOpenPrivate p then reports.map (toString ·.decl.userName) else failed
  let t1 ← tryIO nowMs
  tryIO (trace "check: goal infos done")
  let fields ← tryIO <| baseResponse p tool #[("parse_ms", p.elabMs), ("total_ms", t1 - t0)]
  tryIO (trace "check: base response built")
  return Json.mkObj <| fields.toList ++ [
    ("okay", Json.bool (!p.hasErrors)),
    ("failed_declarations", toJson failed)]

end EurekaEngine
