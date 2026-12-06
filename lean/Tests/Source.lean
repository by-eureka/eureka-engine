import EurekaEngine.Extract
import EurekaEngine.Lemmas

open Lean EurekaEngine

namespace Tests

private def eqValue [BEq α] [Repr α] (label : String) (actual expected : α) : IO Unit := do
  unless actual == expected do
    throw <| IO.userError s!"{label}: expected {repr expected}, got {repr actual}"

def sourceEdits : IO Unit := do
  let src := "αβ\n  x𝔸y\n"
  let pos := RawPos.ofIdx
  eqValue "byte slice" (sliceStr src (pos 2) (pos 4)) "β"
  eqValue "line after a multibyte prefix" (lineStartIdx src (pos 12)) 5
  eqValue "line indentation" (lineIndent src (pos 12)) 2
  eqValue "blank line at EOF" (lineIndent src (pos src.utf8ByteSize)) 0
  let fm := FileMap.ofString src
  let point := toPosition fm (pos 12)
  eqValue "Unicode position" (point.line, point.column) (2, 4)
  eqValue "replace one supplementary character" (splice src (pos 8) (pos 12) "∀") "αβ\n  x∀y\n"
  eqValue "empty edit list" (applyEdits src #[]) src
  eqValue "separate byte edits in reverse order" (applyEdits src #[⟨8, 12, "∀"⟩, ⟨0, 2, "a"⟩]) "aβ\n  x∀y\n"
  eqValue "insertion, deletion and append" (applyEdits src #[⟨14, 14, "end"⟩, ⟨5, 7, ""⟩, ⟨0, 0, "!"⟩])
    "!αβ\nx𝔸y\nend"
  eqValue "overlapping edit skipped, adjacent edit applied"
    (applyEdits "abcdef" #[⟨2, 5, "bad"⟩, ⟨0, 3, "A"⟩, ⟨3, 4, "B"⟩]) "ABef"

  eqValue "line ends are byte offsets" (lineEnds src) #[4, 13]
  eqValue "unterminated final line" (lineEnds "a\nβ") #[1, 4]
  eqValue "empty file" (lineEnds "") #[0]
  eqValue "preserve field after short identifier" (rewrittenIdent `item.proof `A.item `A.renamed) "renamed.proof"
  eqValue "rename across namespaces" (rewrittenIdent `item.proof `A.item `B.«item.with.dot») "B.«item.with.dot».proof"
  eqValue "fully qualified fallback" (rewrittenIdent `alias `A.item `B.renamed) "B.renamed"
  eqValue "expanding a short field access" (expandedIdent `item.proof `A.item) "A.item.proof"
  eqValue "unrelated identifier" (expandedIdent `alias `A.item) "alias"
  let renames := #[(`A, `B), (`A.item, `C.renamed)]
  for order in [renames, renames.reverse] do
    eqValue "most specific rename wins" (renamedConst order `A.item.proof) (some `C.renamed.proof)
    eqValue "outer rename still applies" (renamedConst order `A.other) (some `B.other)
    eqValue "unrelated declaration survives" (renamedConst order `D.item) none
  eqValue "short rename suffix" (renameSuffix `A.old `old `newName) (some `A.newName)
  eqValue "no partial suffix match" (renameSuffix `A.older `old `newName) none
  eqValue "generated lemma avoids existing names" (freshLemmaName #["h", "h_2", "h_1"] "h") "h_3"
  eqValue "free lemma name" (freshLemmaName #["h_1"] "h") "h"
end Tests
