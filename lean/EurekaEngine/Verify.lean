/-
Eureka Engine: `verify_proof`.

Elaborates the formal statement and the candidate separately on the same imports,
then checks that every declaration of the statement is provided by the candidate
with the same kind and type (and value, for definitions that are not sorried),
that structure projections match, and that the candidate's declarations are complete
(no sorry, disallowed axioms, or unsafe code). Optionally checks if the candidate proves the negation.
-/
import Lean
import EurekaEngine.Compat
import EurekaEngine.Util
import EurekaEngine.Frontend
import EurekaEngine.Decls
import EurekaEngine.Check

open Lean Elab Meta

namespace EurekaEngine

private def declaresCompilerSupport (stx : Syntax) : Bool :=
  [`Lean.Parser.Command.syntax, `Lean.Parser.Command.declare_syntax_cat,
   `Lean.Parser.Command.macro, `Lean.Parser.Command.macro_rules,
   `Lean.Parser.Command.elab, `Lean.Parser.Command.elab_rules,
   `Lean.Parser.Command.notation, `Lean.Parser.Command.infix,
   `Lean.Parser.Command.infixl, `Lean.Parser.Command.infixr,
   `Lean.Parser.Command.prefix, `Lean.Parser.Command.postfix,
   `Lean.Parser.Command.initialize].contains (innerCommand stx).getKind

private partial def verificationCommands (t : InfoTree) (found : Array (Name × Syntax))
    (ctx? : Option ContextInfo := none) : Array (Name × Syntax) :=
  match t with
  | .context inner child => verificationCommands child found (inner.mergeIntoOuter? ctx?)
  | .hole _ => found
  | .node info children => Id.run do
    let mut found := found
    match info with
    | .ofTermInfo _ | .ofTacticInfo _ => return found
    | .ofCommandInfo c =>
      -- Syntax and macro definitions may elaborate to compiler support declarations.
      if declaresCompilerSupport c.stx then return found
      if let some ctx := ctx? then found := found.push (ctx.currNamespace, c.stx)
    | _ => pure ()
    return children.foldl (fun acc child => verificationCommands child acc ctx?) found

/-- Verification includes named declarations emitted by command macros.
Several generated declarations can share one source span. -/
private def collectVerificationDecls (p : Processed) : IO (Array Decl) := do
  let written := (← collectDecls p).foldl (init := ({} : Std.HashMap Nat (Array Decl))) fun atCommand d =>
    atCommand.insert d.cmd.index ((atCommand.getD d.cmd.index #[]).push d)
  let mut out := #[]
  for cmd in p.cmds do
    if let some ds := written[cmd.index]? then
      out := out ++ ds
      continue
    if cmd.newConsts.isEmpty || declaresCompilerSupport cmd.stx then continue
    let mut seen : Std.HashSet Name := {}
    let commands := cmd.trees.foldl (fun acc tree => verificationCommands tree acc) #[]
    for (scope, stx) in commands do
      for syn in declsInCommand cmd.index stx do
        let some n := resolveWrittenDecl? cmd syn scope | continue
        if seen.contains n then continue
        seen := seen.insert n
        out := out.push {
          syn := { syn with cmd := cmd.stx }, cmd, name? := some n
          userName := userFacingName n, env := cmd.envAfter }
  return out

/-- A declared constant of the formal statement or the candidate. -/
structure Required where
  decl : Decl
  name : Name
  info : ConstantInfo
  /-- `def x : T := sorry` in the formal statement: an answer to be filled in. -/
  sorriedDef : Bool

/-- The declared constants of a processed file, by user-facing name. -/
def requiredDecls (p : Processed) (decls : Array Decl) : IO (Array Required) := do
  let mut out := #[]
  for d in decls do
    let some n := d.name? | continue
    if d.syn.kind == "example" then continue
    let some ci := d.env.find? n | continue
    let sorried := match ci with
      | .defnInfo v => v.value.hasSorry
      | .opaqueInfo v => v.value.hasSorry
      | _ => false
    out := out.push { decl := d, name := n, info := ci, sorriedDef := sorried && d.syn.kind != "theorem" }
  return out

/-- Kind word of a constant, for "Kind mismatch" messages. -/
def kindWord (d : Decl) : String := d.syn.kind

/-- Follow transparent local definitions to the answers that can become variables. Imported
declarations and fixed opaque constants stay folded. Cache results across the file's definitions. -/
private partial def dependsOnAnswer (env : Environment) (answers : NameSet) (name : Name)
    : StateM (Std.HashMap Name Bool) Bool := do
  if answers.contains name then return true
  if let some result := (← get)[name]? then return result
  if !isLocalConstant env name then return false
  let some (.defnInfo info) := env.find? name | return false
  modify (·.insert name false)
  let deps := info.value.getUsedConstants ++ info.type.getUsedConstants
  let result ← deps.anyM (dependsOnAnswer env answers)
  modify (·.insert name result)
  return result

/-- Transparent definitions to expand in a disproof because they depend on quantified answers. -/
private def derivedAnswerDefs (env : Environment) (sorried : Array Name) : NameSet := Id.run do
  let answers := sorried.foldl (fun (acc : NameSet) name =>
    match env.find? name with
    | some info => if info.levelParams.isEmpty then acc.insert name else acc
    | none => acc) {}
  if answers.isEmpty then return {}
  let collect : StateM (Std.HashMap Name Bool) NameSet := do
    let mut derived : NameSet := {}
    for name in localConstants env do
      if sorried.contains name then continue
      if ← dependsOnAnswer env answers name then derived := derived.insert name
    return derived
  return (collect.run {}).1

/-- Find an answer still referenced by a type after quantification. -/
private def remainingAnswerDependency (env : Environment) (type : Expr)
    (answers : Array Name) : Option Name := Id.run do
  let mut pending := type.getUsedConstants.toList
  let mut visited : NameSet := {}
  while !pending.isEmpty do
    let name :: rest := pending | break
    pending := rest
    if answers.contains name then return some name
    if visited.contains name || !isLocalConstant env name then continue
    visited := visited.insert name
    let some info := env.find? name | continue
    -- A referenced theorem contributes its type. Its proof does not affect the negation.
    let dependencies := match info with
      | .thmInfo thm => thm.type.getUsedConstantsAsSet
      | _ => info.getUsedConstantsAsSet
    pending := dependencies.toList ++ pending
  return none

/-- Check kernel equality in the candidate's environment. When the statement has answer holes,
also require equality without unfolding those definitions, even through aliases or at other universes. -/
def typesMatch (env : Environment) (opts : Options) (useDefEq : Bool) (sorried : Array Name)
    (expected got : Expr) : IO Bool := do
  if expected == got then return true
  if !useDefEq then return false
  if expected.hasLooseBVars || got.hasLooseBVars then return false
  if !kernelIsDefEq env {} expected got then return false
  if sorried.isEmpty then return true
  let result ← (runMetaIn env opts do
    withTransparency .all <|
      withCanUnfoldPred (fun _ info => pure (!sorried.contains info.name)) <|
        isDefEq expected got).toBaseIO
  -- If the restricted comparison cannot establish equality, the signature has not been verified.
  return result.toOption.getD false

/-- The negation of a theorem statement for `verify_negation`: expand derived definitions
and quantify the answers used by the theorem or its answer binders in declaration order. -/
def negatedType (env : Environment) (opts : Options) (sorried : Array Name) (type : Expr)
    (derived : NameSet := {}) : IO Expr := do
  runMetaIn env opts do
    let mut lctx ← getLCtx
    let mut bindings : Std.HashMap Name Expr := {}
    let mut fvars := #[]
    let rewrite (bindings : Std.HashMap Name Expr) (e : Expr) : MetaM Expr := do
      let e ← if derived.isEmpty then pure e else deltaExpand e derived.contains
      return e.replace fun
        | .const n _ => bindings[n]?
        | _ => none
    for name in sorried do
      let some info := env.find? name | continue
      -- A local variable has a fixed universe; polymorphic answers stay constants.
      if !info.levelParams.isEmpty then continue
      let id ← mkFreshFVarId
      lctx := lctx.mkLocalDecl id name (← rewrite bindings info.type)
      bindings := bindings.insert name (.fvar id)
      fvars := fvars.push (.fvar id)
    let body := mkNot (← rewrite bindings type)
    withLCtx lctx (← getLocalInstances) do
      mkForallFVars fvars body (usedOnly := true)

/-- Preserve projection names, field order, and visibility. Compare parent projection types even
when overlapping parents contribute no constructor field. -/
private def structureProjectionMismatch (env : Environment) (opts : Options) (useDefEq : Bool)
    (sorried : Array Name) (req cand : Required) : IO (Option String) := do
  let some expected := getStructureInfo? req.decl.env req.name | return none
  let some actual := getStructureInfo? cand.decl.env cand.name
    | return some "candidate structure metadata is missing"
  if expected.fieldNames != actual.fieldNames then
    return some s!"expected fields {expected.fieldNames.toList}, got {actual.fieldNames.toList}"
  let expectedParents := expected.parentInfo.map (userFacingName ·.projFn)
  let actualParents := actual.parentInfo.map (userFacingName ·.projFn)
  if expectedParents != actualParents then
    return some s!"expected parent projections {expectedParents.toList}, got {actualParents.toList}"
  -- Both field arrays are sorted by field name, and both parent arrays are in source order.
  let projections (info : StructureInfo) :=
    info.fieldInfo.map (·.projFn) ++ info.parentInfo.map (·.projFn)
  for (original, candidate) in (projections expected).zip (projections actual) do
    if !isPrivateName original && isPrivateName candidate then
      return some s!"public projection '{original}' is private in the candidate"
  for (original, candidate) in expected.parentInfo.zip actual.parentInfo do
    let name := userFacingName original.projFn
    let (some expected, some actual) := (req.decl.env.find? original.projFn, cand.decl.env.find? candidate.projFn)
      | return some s!"missing parent projection '{name}'"
    let levels := expected.levelParams.map Level.param
    if expected.levelParams.length != actual.levelParams.length ||
        !(← typesMatch env opts useDefEq sorried expected.type (actual.instantiateTypeLevelParams levels)) then
      return some s!"parent projection '{name}' has a different type"
  return none

/-- Compare one required declaration against the candidate. Returns tool errors. -/
def compareDecl (envC : Environment) (opts : Options) (useDefEq : Bool) (sorried : Array Name)
    (req : Required) (cand? : Option Required) (negate : Bool) (derived : NameSet := {}) : IO (Array String) := do
  let n := req.decl.userName
  if negate && (req.sorriedDef || (cand?.isNone && derived.contains req.name)) then return #[]
  let some cand := cand? | return #[s!"Missing required declaration '{n}'"]
  if req.decl.syn.kind != cand.decl.syn.kind && !(req.decl.syn.kind == "theorem" && cand.decl.syn.kind == "theorem") then
    return #[s!"Kind mismatch for '{n}': candidate has {kindWord cand.decl} but expected {kindWord req.decl}"]
  if !isPrivateName req.name && isPrivateName cand.name then
    return #[s!"Visibility mismatch for '{n}': candidate declaration is private but expected public"]
  -- Instantiate the candidate's universe parameters with the statement's names.
  let what := if req.decl.syn.isTheorem then "Theorem" else "Definition"
  if req.info.levelParams.length != cand.info.levelParams.length then
    return #[s!"{what} '{n}' does not match expected signature: universe parameters differ"]
  let levels := req.info.levelParams.map Level.param
  let candType := cand.info.instantiateTypeLevelParams levels
  let expectedType ← if negate && req.decl.syn.isTheorem then
    negatedType req.decl.env opts sorried req.info.type derived
  else pure req.info.type
  if negate && req.decl.syn.isTheorem && !sorried.isEmpty then
    if let some answer := remainingAnswerDependency req.decl.env expectedType sorried then
      let kind := if (req.decl.env.find? answer).any (!·.levelParams.isEmpty) then
        "universe-polymorphic answer" else "unquantified answer"
      return #[s!"Cannot verify the negation of '{n}': its type depends on {kind} '{userFacingName answer}'"]
  if !(← typesMatch envC opts useDefEq sorried expectedType candType) then
    return #[s!"{what} '{n}' does not match expected signature: expected type {← ppIn envC opts expectedType}, got {← ppIn envC opts candType}"]
  -- Definitions must have the same value, unless the statement left them as sorry.
  match req.info, cand.info with
  | .defnInfo _, .defnInfo _ | .opaqueInfo _, .opaqueInfo _ =>
    if !req.sorriedDef then
      let expected := req.info.value! (allowOpaque := true)
      let actual := (cand.info.value! (allowOpaque := true)).instantiateLevelParams cand.info.levelParams levels
      if !(← typesMatch envC opts useDefEq sorried expected actual) then
        return #[s!"Definition '{n}' does not match expected signature: expected value {← ppIn envC opts expected}, got {← ppIn envC opts actual}"]
  | .inductInfo rv, .inductInfo cv =>
    if rv.ctors != cv.ctors || rv.numParams != cv.numParams || rv.numIndices != cv.numIndices then
      return #[s!"Definition '{n}' does not match expected signature: constructors differ"]
    for c in rv.ctors do
      match envC.find? c, req.decl.env.find? c with
      | some cc, some rc =>
        if !(← typesMatch envC opts useDefEq sorried rc.type (cc.instantiateTypeLevelParams levels)) then
          return #[s!"Definition '{c}' does not match expected signature: expected type {← ppIn envC opts rc.type}, got {← ppIn envC opts cc.type}"]
      | _, _ => return #[s!"Missing required declaration '{c}'"]
    if let some detail ← structureProjectionMismatch envC opts useDefEq sorried req cand then
      return #[s!"Definition '{n}' does not match expected signature: {detail}"]
  | .axiomInfo _, .axiomInfo _ => pure ()
  | .defnInfo _, _ | _, .defnInfo _ =>
    return #[s!"Kind mismatch for '{n}': candidate has {kindWord cand.decl} but expected {kindWord req.decl}"]
  | _, _ => pure ()
  return #[]

structure VerifyOutcome where
  okay : Bool
  toolMsgs : Msgs
  failed : Array String

/-- Run the comparison of every statement declaration plus the candidate validation. -/
def verifyAgainst (pc : Processed) (formal : Array Required) (candidate : Array Required)
    (candDecls : Array Decl) (opts : Options) (useDefEq : Bool) (sorried : Array Name)
    (reports : Array DeclReport) (negate : Bool) (derived : NameSet := {}) : IO VerifyOutcome := do
  let envC := pc.state.env
  let mut tool : Msgs := {}
  let mut failed : Array Name := #[]
  for req in formal do
    let cand? := candidate.find? fun c => c.decl.userName == req.decl.userName
    let errs ← compareDecl envC opts useDefEq sorried req cand? negate derived
    for e in errs do
      tool := tool.error e
    if !errs.isEmpty then failed := failed.push req.decl.userName
  -- Every declaration of the candidate must be complete.
  for w in validationMessages reports do
    tool := tool.error w
  for r in reports do
    if r.failed then failed := failed.push r.decl.userName
  if usesOpenPrivate pc then
    tool := tool.error "Candidate uses banned 'open private' command"
    failed := failed ++ candDecls.map (·.userName)
  let okay := !pc.hasErrors && tool.errors.isEmpty
  let failedStrs := (failed.foldl (fun (acc : Array Name) n => if acc.contains n then acc else acc.push n) #[]).map toString
  return { okay, toolMsgs := tool, failed := failedStrs }

/-- A proof may rely on a candidate axiom only when the statement declares its exact signature. -/
private def matchingStatementAxioms (formal candidate : Array Required) : Array Name :=
  formal.filterMap fun r => do
    guard (r.decl.syn.kind == "axiom")
    let c ← candidate.find? fun c => c.decl.userName == r.decl.userName && c.decl.syn.kind == "axiom"
    guard (r.info.levelParams.length == c.info.levelParams.length)
    guard (r.info.type == c.info.instantiateTypeLevelParams (r.info.levelParams.map Level.param))
    return c.name

def verifyProof (base : BaseEnv) (args : Json) (cancelTk? : Option IO.CancelToken) : EngineM Json := do
  let t0 ← tryIO nowMs
  let formalText ← Args.str args "formal_statement"
  let content ← Args.str args "content"
  let common ← CommonArgs.parse args
  let permitted := (← Args.strList? args "permitted_sorries").getD #[]
  let useDefEq ← Args.bool args "use_def_eq" true
  let verifyNegation ← Args.bool args "verify_negation" false
  let allowStatementAxioms ← Args.bool args "allow_statement_axioms" false
  let allowBvDecide ← Args.bool args "allow_bv_decide" false
  let cfg := common.toConfig cancelTk?
  -- The formal statement.
  let tf0 ← tryIO nowMs
  let pf ← runProcess base cfg formalText common.timeoutSeconds
  let tf1 ← tryIO nowMs
  if pf.hasErrors then
    let msgs ← tryIO (bucketMessages pf.allMessages)
    userError s!"formal_statement does not compile: {msgs.errors.getD 0 ""}"
  let formalDecls ← tryIO (collectVerificationDecls pf)
  let formal ← tryIO (requiredDecls pf formalDecls)
  -- The candidate; the proofs of permitted sorries are not elaborated.
  let permittedNames := permitted.map String.toName
  let cfgC :=
    if permitted.isEmpty then cfg
    else { cfg with skipProofs := .some fun ns decl =>
      let name := qualifyDeclName ns decl[1][1][0].getId
      permittedNames.any (nameEndsWith name) }
  let tc0 ← tryIO nowMs
  let pc ← runProcess base cfgC content common.timeoutSeconds
  let tc1 ← tryIO nowMs
  let candDecls ← tryIO (collectVerificationDecls pc)
  let candidate ← tryIO (requiredDecls pc candDecls)
  let sorried := formal.filter (·.sorriedDef) |>.map (·.name)
  let td0 ← tryIO nowMs
  let assumptions := if allowStatementAxioms then matchingStatementAxioms formal candidate else #[]
  let patterns := if allowBvDecide then #["Lean.ofReduceBool", "*.bv_decide*", "*bvDecide*", "Std.Tactic.BVDecide.*"] else #[]
  let reports ← tryIO (reportDecls pc candDecls patterns permittedNames assumptions)
  -- A statement axiom may be omitted. If the candidate reuses its name for a
  -- definition or theorem, compare the declarations so it cannot specialize the assumption.
  let obligations := formal.filter fun r =>
    r.decl.syn.kind != "axiom" || candidate.any fun c =>
      c.decl.userName == r.decl.userName && c.decl.syn.kind != "axiom"
  let outcome ← tryIO <| verifyAgainst pc obligations candidate candDecls pc.opts useDefEq sorried reports false
  let formalTheorems := formal.filter (·.decl.syn.isTheorem) |>.map (toString ·.decl.userName)
  let negation? ←
    if verifyNegation then
      if formalTheorems.isEmpty then
        let tool := ({} : Msgs).error "Cannot verify a negation without a named theorem in formal_statement"
        pure (some { okay := false, toolMsgs := tool, failed := #[] })
      else
        let derived := derivedAnswerDefs pf.state.env sorried
        let neg ← tryIO <| verifyAgainst pc obligations candidate candDecls pc.opts useDefEq sorried reports true derived
        pure (some neg)
    else pure none
  let td1 ← tryIO nowMs
  let t1 ← tryIO nowMs
  let fields ← tryIO <| baseResponse pc outcome.toolMsgs #[
    ("total_ms", t1 - t0), ("formal_statement_ms", tf1 - tf0), ("declarations_ms", td1 - td0), ("candidate_ms", tc1 - tc0)]
  -- Private field for the gateway's optional Comparator step: what the statement declares.
  let formalDefs := formal.filter (·.sorriedDef) |>.map (toString ·.decl.userName)
  let mut obj := fields.toList ++ [
    ("okay", Json.bool outcome.okay),
    ("failed_declarations", toJson outcome.failed),
    ("_formal_declarations", Json.mkObj [("theorems", toJson formalTheorems), ("definitions", toJson formalDefs)])]
  if let some neg := negation? then
    obj := obj ++ [("negation", Json.mkObj [
      ("okay", Json.bool neg.okay), ("tool_messages", toJson neg.toolMsgs),
      ("failed_declarations", toJson neg.failed)])]
  return Json.mkObj obj

end EurekaEngine
