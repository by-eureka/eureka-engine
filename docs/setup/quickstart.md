# Check your first proof

You’ll check the same theorem in the workbench or with one HTTP request. The example uses Lean 4.35.0 and Mathlib. If you want to keep the proof on your machine, follow [Run locally with Docker](docker.md).

## Try it in the workbench

[Sign in with TACC](https://by-eureka.org/app/signin), then open the [workbench](https://by-eureka.org/app/). If the welcome screen appears, choose **Just show me the editor**. Select [lean-4.35.0](../environments/lean-4.35.0.md) in **Environment**, paste this theorem into the Lean editor, and choose **Check**.

```lean
import Mathlib

theorem eureka_add_zero (n : Nat) : n + 0 = n := by simp
```

Lean simplifies the left side to `n`. A successful check reports `okay: true` and an empty `failed_declarations` list. If the editor highlights an error, the [proof debugging guide](../guides/debug-a-proof.md) shows how to inspect the goal at that line.

## Send the same proof over HTTP

Create a key on the [API keys page](https://by-eureka.org/app/api) after signing in. Set the shell variable `AXLE_API_KEY` to that key. This example uses curl and jq.

```bash
curl --fail-with-body -sS https://by-eureka.org/api/v1/check \
  -H "Authorization: Bearer $AXLE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"environment":"lean-4.35.0","content":"import Mathlib\n\ntheorem eureka_add_zero (n : Nat) : n + 0 = n := by simp"}' |
  jq 'if has("okay") then {okay, failed_declarations, errors: .lean_messages.errors, environment: .info.environment} else . end'
```

```json
{"okay":true,"failed_declarations":[],"errors":[],"environment":"lean-4.35.0"}
```

If the request returns HTTP 401 or 403, check the [authentication guide](configuration.md#authentication). To use your own file or automate checks, see the [CLI](cli-reference.md) and [Python client](python-api.md).

## See what an unfinished proof looks like

Replace `by simp` with `by sorry` and run the same request. Lean accepts a placeholder, so `okay` can still be true. This time `failed_declarations` contains `eureka_add_zero`. If you are grading a solution or checking an AI-generated proof, keep the original statement in a separate input and [verify the candidate against it](../guides/verify-a-proof.md).

## Use another version

Find the exact compiler and library in the [environment directory](../environments/index.md). Each page has a ready-to-run request with that environment's import header. The [live catalog](https://by-eureka.org/v1/environments) lists the environments currently available on the hosted service.
