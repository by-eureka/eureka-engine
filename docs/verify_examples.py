#!/usr/bin/env python3
"""Replay published examples in their pinned, network-isolated Docker workers."""
import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def compare(expected, actual, path):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key, value in expected.items():
            if key not in actual:
                raise ValueError(f"{path}.{key} is missing")
            compare(value, actual[key], f"{path}.{key}")
    elif type(expected) is not type(actual) or expected != actual:
        raise ValueError(f"{path}: expected {expected!r}, received {actual!r}")


def run_examples(environment, release, cases):
    image = "debganguly/eureka-engine@" + release["index_digest"]
    platform = ["--platform", release["platforms"][0]] if len(release["platforms"]) == 1 else []
    command = ["docker", "run", "--rm", "-i", "--network", "none", *platform, image]
    payload = "".join(json.dumps(request) + "\n" for request, expected in cases)
    run = subprocess.run(command, input=payload, text=True, stdout=subprocess.PIPE, check=True, timeout=900)
    replies = [json.loads(line) for line in run.stdout.splitlines()]
    if not replies or replies[0].get("event") != "ready" or replies[0].get("environment") != environment:
        raise ValueError(f"{environment}: missing worker ready event")
    for (request, expected), reply in zip(cases, replies[1:], strict=True):
        case = f"{environment}/{request['id']}"
        if reply.get("id") != request["id"]:
            raise ValueError(f"{case}: unexpected reply ID")
        compare(expected, reply["result"], case)
        print(f"{case} passed", flush=True)


def tool_examples():
    tools = json.loads((ROOT / "gateway/tools.json").read_text())
    examples = {}
    for name, tool in tools.items():
        tokens = shlex.split(tool["http_example"].replace("\\\n", " "))
        args = json.loads(tokens[tokens.index("-d") + 1])
        environment = args.pop("environment")
        request = {"id": name, "tool": name, "args": args}
        examples.setdefault(environment, []).append((request, json.loads(tool["example_response"])))
    return examples


def version_examples(name):
    page = (ROOT / "docs/environments" / f"{name}.md").read_text()
    block = re.search(r"^```lean\n(.*?)\n```$", page, re.M | re.S)
    if not block:
        raise ValueError(f"{name}: no Lean example in the version guide")
    source = block[1]
    statement, separator, _ = source.partition(":= by")
    if not separator:
        raise ValueError(f"{name}: expected a theorem with a tactic proof")
    placeholder = statement + ":= by sorry"
    check = {"id": "check", "tool": "check", "args": {"content": source}}
    cases = [(check, {"okay": True, "failed_declarations": [], "lean_messages": {"errors": []}})]
    for case, candidate, verdict in [("complete", source, True), ("placeholder", placeholder, False)]:
        request = {"id": case, "tool": "verify_proof", "args": {"formal_statement": placeholder, "content": candidate}}
        cases.append((request, {"okay": verdict}))
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version-guides", nargs="*", metavar="ENV",
                        help="replay selected environment guides, or all published versions if no names follow")
    args = parser.parse_args()
    releases = json.loads((ROOT / "docs/image-releases.json").read_text())
    if args.version_guides is None:
        for name, cases in tool_examples().items():
            run_examples(name, releases[name], cases)
    else:
        names = args.version_guides or releases
        for name in names:
            if name not in releases:
                parser.error(f"Unknown environment {name}")
        for name in dict.fromkeys(names):
            run_examples(name, releases[name], version_examples(name))


if __name__ == "__main__":
    main()
