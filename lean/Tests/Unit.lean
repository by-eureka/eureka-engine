import Tests.Arguments
import Tests.Check
import Tests.Disprove
import Tests.Dispatch
import Tests.Extract
import Tests.Lemmas
import Tests.Merge
import Tests.Repair
import Tests.Transform
import Tests.Verification
import Tests.Selection
import Tests.Source

def main : IO Unit := do
  Tests.arguments
  Tests.checkOptions
  Tests.deadlines
  Tests.selection
  Tests.sourceEdits
  Lean.initSearchPath (← Lean.findSysroot)
  unsafe Lean.enableInitializersExecution
  let env ← EurekaEngine.importModulesCompat #[{ module := `Init }] {}
  Tests.sourceTransforms env
  Tests.normalization env
  Tests.declarationRenames env
  Tests.toolDispatch env
  Tests.verification env
  Tests.compareDeclarations env
  Tests.verifyOpaqueValues env
  Tests.verifyAllowedProofs env
  Tests.repairEdits env
  Tests.returnedLineEndings
  Tests.proofHoles env
  Tests.repairDecisions env
  Tests.repairPasses env
  Tests.simplifyBinders env
  Tests.suggestedProofEdits env
  Tests.simplifySelectedProofs env
  Tests.scopedProofRepairs env
  Tests.mergeComparisons env
  Tests.mergeDecisions env
  Tests.mergeScopes env
  Tests.lemmaLifting env
  Tests.extraction env
  Tests.disproofAttempts env
