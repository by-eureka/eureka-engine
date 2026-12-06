#!/usr/bin/env python3
"""A stand-in for the Lean worker that speaks the gateway's line protocol.

    python3 gateway/fake_worker.py --env lean-4.33.0

Prints the ready line, then answers every request on stdin with an AXLE-shaped body whose
`content` echoes the input. Lines in `content` of the form `-- fake: <hook>` change what
happens, so tests can provoke every failure path:
  -- fake: sleep N          take N seconds (ignores timeout_seconds, so the gateway's hard limit fires)
  -- fake: crash            exit with code 1 without answering
  -- fake: oom              exit with code 137, as a worker killed by its memory limit does
  -- fake: garbage          print a line that is not JSON
  -- fake: user_error       answer {"user_error": ...}
  -- fake: internal_error   answer {"internal_error": ...}
  -- fake: lean_error MSG   answer okay=false with MSG in lean_messages.errors
Stderr is log output; the gateway relays it.
"""

import argparse
import json
import os
import re
import sys
import time

HOOK = re.compile(r"^--[ \t]*fake:[ \t]*(\w+)(?:[ \t]+([^\r\n]*))?\r?$", re.MULTILINE)


def respond(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def handle(tool: str, args: dict) -> dict:
    if tool == "merge":
        documents = args.get("documents")
        if not isinstance(documents, list):
            return {"user_error": "invalid args: documents: List expected"}
        content = "\n".join(documents)
    else:
        content = args.get("content")
        if not isinstance(content, str):
            return {"user_error": "invalid args: content: String expected"}
    started = time.monotonic()
    errors = []
    for hook, arg in HOOK.findall(content):
        if hook == "sleep":
            time.sleep(float(arg))
        elif hook == "crash":
            print("fake worker: crashing on request", file=sys.stderr, flush=True)
            os._exit(1)
        elif hook == "oom":
            os._exit(137)
        elif hook == "garbage":
            sys.stdout.write("this is not JSON\n")
            sys.stdout.flush()
        elif hook == "user_error":
            return {"user_error": arg or "fake user error"}
        elif hook == "internal_error":
            return {"internal_error": arg or "fake internal error"}
        elif hook == "lean_error":
            errors.append(arg or "fake Lean error")
    total_ms = int((time.monotonic() - started) * 1000) + 2
    return {
        "okay": not errors,
        "content": content + "\n",
        "lean_messages": {"errors": errors, "warnings": [], "infos": []},
        "tool_messages": {"errors": [], "warnings": [], "infos": []},
        "timings": {"parse_ms": 1, "total_ms": total_ms},
        "failed_declarations": [],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", default=os.environ.get("EUREKA_ENVIRONMENT", "fake"),
                        help="environment name for the ready line")
    parser.add_argument("--startup-seconds", type=float, default=0.0, help="delay before the ready line")
    options = parser.parse_args()
    time.sleep(options.startup_seconds)
    respond({"event": "ready", "environment": options.env, "imports": ["Mathlib"], "import_ms": 1})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            result = handle(request["tool"], request.get("args") or {})
        except (ValueError, KeyError, TypeError) as error:
            print(f"fake worker: bad request line: {error}", file=sys.stderr, flush=True)
            result = {"internal_error": f"bad request line: {error}"}
            request = {}
        respond({"id": request.get("id"), "result": result})


if __name__ == "__main__":
    main()
