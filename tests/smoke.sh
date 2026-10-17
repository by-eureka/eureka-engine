#!/usr/bin/env bash
# Smoke-test a running deployment: catalog, status, docs, and one request per tool family.
#
#   tests/smoke.sh                      # against http://127.0.0.1:8420
#   tests/smoke.sh https://by-eureka.org  [environment]
#
# Prints one line per check; exits non-zero if any fails. Needs curl and python3.
set -uo pipefail
BASE=${1:-http://127.0.0.1:8420}
ENV_NAME=${2:-}
fail=0

check() {  # name, python expression over the parsed JSON in `r`
    local name=$1 expr=$2
    if python3 -c "import json,sys; r=json.load(sys.stdin); assert ($expr), r" <<< "$BODY" 2>/dev/null; then
        echo "ok   $name"
    else
        echo "FAIL $name: $(echo "$BODY" | head -c 300)"
        fail=1
    fi
}
post() {  # tool, json args (without environment)
    BODY=$(curl -s -m 600 -X POST "$BASE/api/v1/$1" -H 'Content-Type: application/json' \
        -d "$(python3 -c "import json,sys; a=json.loads(sys.argv[1]); a['environment']='$ENV_NAME'; print(json.dumps(a))" "$2")")
}

BODY=$(curl -s -m 30 "$BASE/v1/environments")
check "environments listed" "isinstance(r, list) and len(r) > 0"
if [ -z "$ENV_NAME" ]; then
    ENV_NAME=$(python3 -c "import json,sys; print(json.load(sys.stdin)[0]['name'])" <<< "$BODY")
fi
echo "     using environment $ENV_NAME"
BODY=$(curl -s -m 30 "$BASE/v1/status");            check "status healthy" "r['status'] == 'healthy'"
BODY=$(curl -s -m 30 "$BASE/v1/tools");             check "tools metadata" "len(r) == 16"
BODY=$(curl -s -m 30 "$BASE/v1/docs/pages.json");   check "docs manifest" "len(r['pages']) > 10"

post check '{"content": "import Mathlib\ntheorem t : 1 + 1 = 2 := by decide"}'
check "check okay" "r['okay'] is True and r['failed_declarations'] == []"
post verify_proof '{"formal_statement": "theorem t (a b : Nat) : a + b = b + a := by sorry", "content": "theorem t (a b : Nat) : a + b = b + a := Nat.add_comm a b"}'
check "verify_proof okay" "r['okay'] is True"
post verify_proof '{"formal_statement": "theorem t : 2 = 2 := by sorry", "content": "theorem t : 1 = 1 := rfl"}'
check "verify_proof rejects" "r['okay'] is False and 'does not match' in r['tool_messages']['errors'][0]"
post extract_decls '{"content": "def d (n : Nat) : Nat := 2 * n\ntheorem p (n : Nat) : d n = 2 * n := rfl"}'
check "extract_decls" "set(r['documents']) == {'d', 'p'} and r['documents']['p']['local_value_dependencies'] == ['d']"
post extract_proof_states '{"content": "theorem t (n : Nat) : n + 0 = n := by\n  simp"}'
check "extract_proof_states" "r['proof_states'][0]['proof_state'].endswith('n + 0 = n') and r['proof_states'][-1]['proof_state'] == 'no goals'"
post theorem2sorry '{"content": "theorem t : 1 = 1 := rfl"}'
check "theorem2sorry" "r['content'].strip().endswith(':= sorry')"
post rename '{"content": "theorem a : 1 = 1 := rfl\ntheorem b : 1 = 1 := a", "declarations": {"a": "c"}}'
check "rename" "'theorem b : 1 = 1 := c' in r['content']"
post have2lemma '{"content": "theorem t (p : Prop) (hp : p) : p := by\n  have h : p := hp\n  exact h"}'
check "have2lemma" "r['lemma_names'] == ['t.h']"
post sorry2lemma '{"content": "theorem t (p : Prop) : p := by\n  sorry"}'
check "sorry2lemma" "r['lemma_names'] == ['t.sorried']"
post repair_proofs '{"content": "theorem t : 1 = 1 := by\n  rfl\n  simp"}'
check "repair_proofs" "r['okay'] is True and r['repair_stats']['remove_extraneous_tactics'] == 1"
post simplify_theorems '{"content": "theorem t : 1 = 1 := by rfl <;> rfl"}'
check "simplify_theorems" "'by rfl' in r['content'] and '<;>' not in r['content']"
post disprove '{"content": "theorem t : 2 = 3 := sorry"}'
check "disprove" "r['disproved_theorems'] == ['t']"
post merge '{"documents": ["theorem a : 1 = 1 := rfl", "theorem b : 2 = 2 := rfl"]}'
check "merge" "'theorem a' in r['content'] and 'theorem b' in r['content']"
post normalize '{"content": "section\ntheorem t : 1 = 1 := rfl\nend"}'
check "normalize" "r['normalize_stats'].get('remove_sections') == 2"
post check '{"content": "theorem t : 1 = 1 := rfl", "environment": "nope"}'
BODY=$(curl -s -m 30 -X POST "$BASE/api/v1/check" -H 'Content-Type: application/json' -d '{"content": "x", "environment": "nope"}')
check "unknown environment" "'Unknown environment' in r['user_error']"

exit $fail
