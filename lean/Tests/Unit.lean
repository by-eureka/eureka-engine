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
import Tests.Worker

private def runTransformTests (env : Lean.Environment) : IO Unit := do
  Tests.sourceTransforms env
  Tests.eraseGeneratedProofArguments env
  Tests.eraseDeclarationSignatures env
  Tests.eraseSectionParameters env
  Tests.eraseUniverseBodyReferences env
  Tests.eraseLocalProofs env
  Tests.eraseInferredHaveTypes env
  Tests.eraseHaveSelection env
  Tests.eraseWrittenMacroHaves env
  Tests.rewrittenNumeralTypes env
  Tests.normalization env
  Tests.normalizationNameScopes env
  Tests.normalizationScopes env
  Tests.normalizationLocalSettings env
  Tests.normalizationValueFailsafe env
  Tests.normalizationGeneratedNames env
  Tests.normalizationDiagnosticFailsafe env
  Tests.commandLocalOpens env
  Tests.namespaceOpens env
  Tests.declarationRenames env
  Tests.generatedDeclarationRenames env

private def runFrontendAndWorkerTests (base : EurekaEngine.BaseEnv) : IO Unit := do
  Tests.frontendDeadlines base
  Tests.diagnosticDeadlines
  Tests.diagnosticTiming base
  Tests.checkDiagnostics base
  Tests.checkGeneratedDeclarations base
  Tests.checkGeneratedMutualDeclarations base
  Tests.checkGeneratedSelection base
  Tests.declarationAttribution base
  Tests.scratchContexts base
  Tests.importHandling base
  Tests.importOrder base
  Tests.workerRequests base
  Tests.strictRequests base
  Tests.strictReplyIsolation base
  Tests.strictReaderLifetimes
  Tests.workerStartup
  Tests.workerPipeFailures base
  Tests.toolDispatch base.env
  Tests.publishedInputErrors base

private def runVerificationTests (env : Lean.Environment) : IO Unit := do
  Tests.verification env
  Tests.verifyGeneratedDeclarations env
  Tests.verifyStableGeneratedDiagnostics env
  Tests.verifyRepairedHygienicProofs env
  Tests.verifyRepairedHygienicValues env
  Tests.verifyHygienicDeclarations env
  Tests.verifyHygienicTypes env
  Tests.compareDeclarations env
  Tests.verifyNumeralDiagnostics env
  Tests.verifyRepairedDefinition env
  Tests.verifyOpaqueValues env
  Tests.verifyAbstractAnswerDefinitions env
  Tests.verifyAllowedProofs env
  Tests.verifyDeclarationVisibility env
  Tests.verifyModuleImports env
  Tests.verifyModuleAxiomPolicy env
  Tests.verifyStatementAxioms env
  Tests.verifyQuantifiedNegations env
  Tests.verifyIndexedConstructors env
  Tests.verifyStructureProjections env
  Tests.verifyDependentNegation env
  Tests.verifyNegationWithAnswerAliases env
  Tests.verifyNegationWithUnquantifiedAnswers env
  Tests.permittedMutualProofs env
  Tests.permittedGeneratedProofs env
  Tests.permittedHygienicProofs env

private def runRepairTests (env : Lean.Environment) : IO Unit := do
  Tests.repairEdits env
  Tests.simpArgumentEdits env
  Tests.simplifyTacticCandidates env
  Tests.returnedLineEndings
  Tests.proofHoles env
  Tests.repairDecisions env
  Tests.repairPasses env
  Tests.repairSelection env
  Tests.terminalRepairBoundaries env
  Tests.terminalRepairMacroProofs env
  Tests.insertWrittenMacroPlaceholders env
  Tests.removeExtraneousMacroTactics env
  Tests.terminalRepairMixedGoals env
  Tests.nestedOpenGoalRepairs env
  Tests.terminalRepairElaboratedHoles env
  Tests.nestedOptionRepairs env
  Tests.selectedOptionRepairs env
  Tests.simplifyBinders env
  Tests.simplifyAlternatives env
  Tests.suggestedProofEdits env
  Tests.simplifySelectedProofs env
  Tests.simplifyGeneratedProofs env
  Tests.simplifyLinterHintTrivia env
  Tests.kernelTacticRepairs env
  Tests.scopedProofRepairs env

private def runMergeTests (env : Lean.Environment) : IO Unit := do
  Tests.mergeHeaders
  Tests.mergeComparisons env
  Tests.mergeChallengeSignatures env
  Tests.mergeAlternateComments env
  Tests.mergeDecisions env
  Tests.mergeGeneratedProofs env
  Tests.mergeScopes env
  Tests.mergeSimpRegistrations env
  Tests.mergeSimpPatterns env

private def runLemmaTests (env : Lean.Environment) : IO Unit := do
  Tests.coreLemmaLifting env
  Tests.generatedLemmaLifting env
  Tests.liftedImplicitArguments env
  Tests.liftedSectionVariables env
  Tests.quotedLiftedNames env
  Tests.liftedNamespaceReferences env
  Tests.reconstructedLemmaCalls env
  Tests.mergedLemmaBinderStyles env
  Tests.liftedNumeralTypes env
  Tests.typedLocalDefinitions env
  Tests.copiedTacticLocals env
  Tests.inferredTacticLocals env
  Tests.proofOnlyUniverses env
  Tests.tacticOnlyUniverses env
  Tests.liftedHoleUniverses env
  Tests.recursiveLemmaBodies env
  Tests.liftingSiteCancellation env
  Tests.liftingCancellationDuringPrinting env
  Tests.focusedUnsolvedGoals env
  Tests.repeatedHaveBodies env
  Tests.closedLemmaStatements env
  Tests.lemmaLifting env
  Tests.repeatedTermHoles env
  Tests.proofLocalScopes env
  Tests.proofLocalOptions
  Tests.liftTermSnapshots env

private def runExtractionTests (base : EurekaEngine.BaseEnv) : IO Unit := do
  Tests.extractionTypeHashes base
  Tests.extractionSyntacticShadowing base
  Tests.reportedInstanceSelection base
  Tests.extractionLocalOpens base
  Tests.extractionMacroScopes base
  Tests.extractionGeneratedDeclarations base
  Tests.extractionGeneratedDependencies base
  Tests.extractionInferredTacticDependencies base
  Tests.proofStatesAtLineEnds base
  Tests.proofStateOutputLimit base
  Tests.extractionNumeralTypes base
  Tests.extractAnonymousExamples base
  Tests.extractAnonymousInstance base
  Tests.extraction base.env
  Tests.extractionWithoutProofs base.env
  Tests.extractMutualWithoutProofs base.env

private def runDisproofTests (env : Lean.Environment) : IO Unit := do
  Tests.disproofGeneratedDeclarations env
  Tests.disproofHygienicDeclarations env
  Tests.disproofModuleImports env
  Tests.disproofPrintedInstances env
  Tests.disproofAttempts env
  Tests.disproofTacticDiagnostics env
  Tests.disproofTacticScripts env
  Tests.disproofCancellation env
  Tests.disproofUniverses env
  Tests.disproofNumeralTypes env
  Tests.disproofDeclarationScope env
  Tests.disproofProofOnlyUniverses env

def main (args : List String) : IO Unit := do
  if args.head? == some "--strict-request" then return ← Tests.strictPeer args
  Tests.arguments
  Tests.checkOptions
  Tests.deadlines
  Tests.warmDeadlines
  Tests.selection
  Tests.sourceEdits
  Lean.initSearchPath (← Lean.findSysroot)
  unsafe Lean.enableInitializersExecution
  let env ← EurekaEngine.importModulesCompat #[{ module := `Init }] {}
  runTransformTests env
  let (header, _, _) ← Lean.Parser.parseHeader (Lean.Parser.mkInputContext "import Init\n" "-")
  let base : EurekaEngine.BaseEnv := { env, name := "core", headerText := "import Init", imports := Lean.Elab.headerToImports header }
  runFrontendAndWorkerTests base
  runVerificationTests env
  runRepairTests env
  runMergeTests env
  runLemmaTests env
  runExtractionTests base
  runDisproofTests env
