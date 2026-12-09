import EurekaEngine.Decls

open Lean Elab

namespace EurekaEngine

private def declaresCompilerSupport (stx : Syntax) : Bool :=
  [`Lean.Parser.Command.syntax, `Lean.Parser.Command.declare_syntax_cat,
   `Lean.Parser.Command.macro, `Lean.Parser.Command.macro_rules,
   `Lean.Parser.Command.elab, `Lean.Parser.Command.elab_rules,
   `Lean.Parser.Command.notation, `Lean.Parser.Command.infix,
   `Lean.Parser.Command.infixl, `Lean.Parser.Command.infixr,
   `Lean.Parser.Command.prefix, `Lean.Parser.Command.postfix,
   `Lean.Parser.Command.initialize].contains (innerCommand stx).getKind

private partial def elaboratedCommands (t : InfoTree) (found : Array (Name × Syntax))
    (ctx? : Option ContextInfo := none) : Array (Name × Syntax) :=
  match t with
  | .context inner child => elaboratedCommands child found (inner.mergeIntoOuter? ctx?)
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
    return children.foldl (fun acc child => elaboratedCommands child acc ctx?) found

/-- Collect written declarations and named declarations emitted by command macros.
Several generated declarations can share one source span. -/
def collectElaboratedDecls (p : Processed) : IO (Array Decl) := do
  let written := (← collectDecls p).foldl (init := ({} : Std.HashMap Nat (Array Decl))) fun atCommand d =>
    atCommand.insert d.cmd.index ((atCommand.getD d.cmd.index #[]).push d)
  let mut out := #[]
  for cmd in p.cmds do
    if let some ds := written[cmd.index]? then
      out := out ++ ds
      continue
    if cmd.newConsts.isEmpty || declaresCompilerSupport cmd.stx then continue
    let mut seen : Std.HashSet Name := {}
    let mut generated := #[]
    let commands := cmd.trees.foldl (fun acc tree => elaboratedCommands tree acc) #[]
    for (scope, stx) in commands do
      for syn in declsInCommand cmd.index stx do
        let some n := resolveWrittenDecl? cmd syn scope | continue
        if seen.contains n then continue
        seen := seen.insert n
        generated := generated.push {
          syn := { syn with cmd := cmd.stx }, cmd, name? := some n
          userName := userFacingName n, env := cmd.envAfter, generated := true }
    out := out ++ Decl.withCommandDeclarations generated
  return out

/-- Give hygienic generated declarations stable API names. Lean's macro scope numbers
can vary between elaboration passes, so keep them only in the underlying constant. -/
def stableGeneratedNames (decls : Array Decl) : Array Decl := Id.run do
  let needsName (d : Decl) := d.generated && d.userName.hasMacroScopes
  if !decls.any needsName then return decls
  let mut used := Std.HashSet.ofArray (decls.filterMap fun d =>
    if needsName d then none else some d.userName)
  let mut out := #[]
  for d in decls do
    if !needsName d then
      out := out.push d
      continue
    let stem := d.userName.eraseMacroScopes
    let mut name := stem
    let mut suffix := 1
    while used.contains name do
      name := stem.str s!"_generated_{suffix}"
      suffix := suffix + 1
    used := used.insert name
    out := out.push { d with userName := name }
  return out

def resolveElaboratedSelection (fm : FileMap) (sel : Selection) (decls : Array Decl) :
    Except String (Array Decl) := do
  let entries := decls.map fun d =>
    let name := if d.name?.isSome && d.syn.shortName?.isSome then d.userName
      else syntacticName fm d.cmd.currNamespace d.syn
    (d.syn, name)
  let selected ← resolveSelectionIndices sel entries (reportedInstanceNames decls)
  return decls.zipIdx.filterMap fun (d, i) =>
    if selected.binSearchContains i (· < ·) then some d else none

end EurekaEngine
