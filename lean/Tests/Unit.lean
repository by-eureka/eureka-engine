import Tests.Arguments
import Tests.Check
import Tests.Selection
import Tests.Source

def main : IO Unit := do
  Tests.arguments
  Tests.checkOptions
  Tests.deadlines
  Tests.selection
  Tests.sourceEdits
