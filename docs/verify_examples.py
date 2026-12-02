#!/usr/bin/env python3
"""Run the tool reference examples in their pinned Docker workers and compare the published fields."""
import json
from pathlib import Path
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


def main():
    tools = json.loads((ROOT / "gateway/tools.json").read_text())
    releases = json.loads((ROOT / "docs/image-releases.json").read_text())
    examples = {}
    for name, tool in tools.items():
        tokens = shlex.split(tool["http_example"].replace("\\\n", " "))
        args = json.loads(tokens[tokens.index("-d") + 1])
        environment = args.pop("environment")
        examples.setdefault(environment, []).append({"id": name, "tool": name, "args": args})

    for environment, requests in examples.items():
        release = releases[environment]
        image = "debganguly/eureka-engine@" + release["index_digest"]
        platform = ["--platform", release["platforms"][0]] if len(release["platforms"]) == 1 else []
        command = ["docker", "run", "--rm", "-i", "--network", "none", *platform, image]
        payload = "".join(json.dumps(request) + "\n" for request in requests)
        run = subprocess.run(command, input=payload, text=True, stdout=subprocess.PIPE, check=True, timeout=900)
        replies = [json.loads(line) for line in run.stdout.splitlines()]
        if not replies or replies[0].get("event") != "ready" or replies[0].get("environment") != environment:
            raise ValueError(f"{environment}: missing worker ready event")
        for request, reply in zip(requests, replies[1:], strict=True):
            name = request["tool"]
            if reply.get("id") != name:
                raise ValueError(f"{environment}/{name}: unexpected reply ID")
            compare(json.loads(tools[name]["example_response"]), reply["result"], name)
            print(f"{environment}: {name} passed", flush=True)


if __name__ == "__main__":
    main()
