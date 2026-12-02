#!/usr/bin/env python3
"""Generate docs/tools/<tool>.md from gateway/tools.json.

    python3 docs/generate.py

Each tool page lists the inputs and outputs with their full descriptions, the extra
sections the metadata carries (in its order), and the HTTP, Python and example-response
snippets. Hand-written pages (index, setup/*) live next to them. The gateway serves
the whole docs/ tree machine-readably under /v1/docs. Standard library only.
"""

import argparse
import json
import re
from pprint import pformat
from pathlib import Path

from environments import directory, environment_page

ROOT = Path(__file__).resolve().parent.parent
TOOLS = json.loads((ROOT / "gateway/tools.json").read_text())
OUT = ROOT / "docs/tools"
BASE_URL = "https://by-eureka.org"


def fmt_default(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "`True`" if value else "`False`"
    return f"`{value}`"


def type_word(spec: dict) -> str:
    return {
        "text": "str", "textarea": "str", "textarea_list": "list[str]", "list": "list",
        "dict": "dict", "number": "number", "checkbox": "bool",
    }.get(spec.get("type", ""), spec.get("type", ""))


def indent(text: str, prefix: str = "    ") -> str:
    return "\n".join(prefix + line if line.strip() else line for line in text.splitlines())


def inputs_section(tool: dict) -> str:
    out = ["## Input Parameters", ""]
    for spec in tool.get("inputs", []):
        bits = [f"`{spec['name']}`", type_word(spec)]
        if spec.get("required"):
            bits.append("required")
        elif "default" in spec and spec["default"] is not None:
            bits.append(f"default: {fmt_default(spec['default'])}")
        bits.append(spec.get("description", ""))
        out.append("??? \"" + " · ".join(bits).replace('"', "'") + "\"")
        out.append(indent(spec.get("details") or spec.get("description", "")))
        out.append("")
    return "\n".join(out)


def outputs_section(tool: dict) -> str:
    out = ["## Output Fields", ""]
    for spec in tool.get("outputs", []):
        bits = [f"`{spec['name']}`", spec.get("type", "")]
        if spec.get("optional"):
            bits.append("optional")
        bits.append(spec.get("description", ""))
        out.append("??? \"" + " · ".join(bits).replace('"', "'") + "\"")
        out.append(indent(spec.get("details") or spec.get("description", "")))
        out.append("")
    return "\n".join(out)


def http_section(name: str, tool: dict) -> str:
    example = tool.get("http_example", "").replace("https://axle.axiommath.ai", BASE_URL)
    example = re.sub(r"curl -s -X POST ", 'curl --fail-with-body -sS -H "Authorization: Bearer $AXLE_API_KEY" -H "Content-Type: application/json" -X POST ', example)
    first, _, additional = example.partition("\n\n")
    extra = ""
    if additional:
        extra = '\n??? "Another request"\n' + indent("```bash\n" + additional + "\n```") + "\n"
    return ("## HTTP API\n\nSet `AXLE_API_KEY` to your [gateway key](../setup/configuration.md#authentication). "
            "Run the example with curl and jq, or use [Python](#python-api) or the [CLI](#cli).\n\n```bash\n"
            + first + "\n```\n" + extra)


def python_section(name: str, tool: dict) -> str:
    # Keep the executable client example and its HTTP counterpart on the same input.
    match = re.search(r"-d '(.*?)'(?:\s*\||\s*$)", tool["http_example"], re.S)
    if not match:
        raise ValueError(f"Missing JSON example for {name}")
    request = json.loads(match[1])
    args = []
    for key, value in request.items():
        if isinstance(value, str) and "\n" in value:
            lines = "\n".join("    " + repr(line) for line in value.splitlines(keepends=True))
            args.append(f"{key}=(\n{lines}\n),")
        else:
            literal = pformat(value, width=74 - len(key), compact=True)
            literal = literal.replace("\n", "\n" + " " * (len(key) + 1))
            args.append(f"{key}={literal},")
    call_args = indent("\n".join(args), prefix="            ")
    program = (
        "import asyncio\nimport os\nfrom axle import AxleClient\n\n"
        "async def main():\n"
        f'    url = os.environ.get("AXLE_API_URL", "{BASE_URL}")\n'
        "    async with AxleClient(url=url) as client:\n"
        f"        result = await client.{name}(\n{call_args}\n        )\n"
        "        print(result)\n\nasyncio.run(main())"
    )
    examples = tool.get("python_example", "")
    extra = ""
    if examples:
        extra = '\n\n??? "Additional client options"\n' + indent(
            "Inside an async client context, `axle` is your AxleClient instance. "
            "Supply your own Lean source strings for file variables.\n\n```python\n" + examples + "\n```")
    return ("## Python API\n\nInstall `axiom-axle` and set your [hosted API key](../setup/configuration.md#authentication)."
            "\n\n```python\n" + program + "\n```" + extra + "\n")


def response_section(tool: dict) -> str:
    sample = "```json\n" + tool["example_response"] + "\n```"
    return ("## Example Response\n\n" + tool["example_summary"]
            + '\n\n??? "View JSON fields from this run"\n' + indent(sample) + "\n")


def cli_section(name: str, tool: dict) -> str:
    examples = tool.get("cli_examples", [])
    if not examples:
        return ""
    body = "\n".join(examples)
    return (f"## CLI\n\nWith the `axle` CLI (`pip install axiom-axle`) pointed at this server "
            f"(`export AXLE_API_URL={BASE_URL}`):\n\n```bash\n" + body + "\n```\n")


def page(name: str, tool: dict) -> str:
    parts = [f"# {name}", ""]
    if tool.get("deprecated"):
        parts += ["!!! warning \"Deprecated\"", indent(tool["deprecated"]), ""]
    parts += [tool.get("details", tool.get("description", "")), ""]
    parts.extend([http_section(name, tool), "", response_section(tool), ""])
    sections = tool.get("sections") or {}
    builtins = {
        "__inputs__": lambda: inputs_section(tool),
        "__outputs__": lambda: outputs_section(tool),
        "__python__": lambda: python_section(name, tool),
        "__cli__": lambda: cli_section(name, tool),
    }
    if not any(key.startswith("__") for key in sections):
        sections = {**sections, **dict.fromkeys(builtins)}
    for key, section in sections.items():
        if key in ("__http__", "__response__"):
            continue
        if key in builtins:
            parts += [builtins[key](), ""]
        else:
            parts += [f"## {key}", "", section, ""]
    text = "\n".join(parts)
    text = text.replace("https://axle.axiommath.ai/v1/docs/tools/", "").replace("https://axle.axiommath.ai", BASE_URL)
    links = []
    if name in ("check", "extract_proof_states"):
        links.append("[Find the failing line in a proof](../guides/debug-a-proof.md)")
    if name in ("verify_proof", "check", "repair_proofs"):
        links.append("[Verify a candidate against a statement](../guides/verify-a-proof.md)")
    if name == "verify_proof":
        links.append("[Verify a proof in CI](../guides/verify-in-ci.md)")
    links.extend(["[Choose an environment](../environments/index.md)", "[All tools](index.md)",
                  "[Run a worker locally](../setup/docker.md)"])
    text += "\n## Related guides\n\n" + "\n".join("- " + link for link in links) + "\n"
    # Links such as (verify_proof.md) stay relative; collapse runs of blank lines.
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def main():
    parser = argparse.ArgumentParser(description="Generate tool and environment documentation")
    parser.add_argument("--check", action="store_true", help="verify committed pages without writing")
    args = parser.parse_args()
    envs = json.loads((ROOT / "environments.json").read_text())["environments"]
    releases = json.loads((ROOT / "docs/image-releases.json").read_text())
    pages = {OUT / f"{name}.md": page(name, tool) for name, tool in TOOLS.items()}
    docker_template = (ROOT / "docs/templates/docker.md.in").read_text()
    example = releases["lean-4.35.0"]
    platforms = example["platforms"]
    platform_flag = f" --platform {platforms[0]}" if len(platforms) == 1 else ""
    pages[ROOT / "docs/setup/docker.md"] = (docker_template.replace("{EXAMPLE_INDEX_DIGEST}", example["index_digest"])
                                            .replace("{EXAMPLE_PLATFORM_FLAG}", platform_flag))
    env_dir = ROOT / "docs/environments"
    pages[env_dir / "index.md"] = directory(envs, releases)
    for env in envs:
        pages[env_dir / (env["name"] + ".md")] = environment_page(env, releases.get(env["name"]), envs)
    stale = sorted(set(env_dir.glob("*.md")) - pages.keys())
    if stale:
        raise SystemExit("Remove obsolete generated environment guides: " + ", ".join(str(p) for p in stale))
    for path, content in pages.items():
        if args.check:
            if not path.exists() or path.read_text() != content:
                raise SystemExit(f"Regenerate {path.relative_to(ROOT)} with python3 docs/generate.py")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
    print(f"{len(pages)} generated pages {'checked' if args.check else 'written'}")


if __name__ == "__main__":
    main()
