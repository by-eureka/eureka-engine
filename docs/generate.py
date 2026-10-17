#!/usr/bin/env python3
"""Generate docs/tools/<tool>.md from gateway/tools.json.

    python3 docs/generate.py

Each tool page lists the inputs and outputs with their full descriptions, the extra
sections the metadata carries (in its order), and the HTTP, Python and example-response
snippets. Hand-written pages (index, setup/*) live next to them. The gateway serves
the whole docs/ tree machine-readably under /v1/docs. Standard library only.
"""

import json
import re
from pathlib import Path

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
    return "## HTTP API\n\n```bash\n" + example + "\n```\n"


def python_section(tool: dict) -> str:
    text = tool.get("python_example", "")
    note = ("The official `axiom-axle` Python client works unchanged against this deployment: "
            f"set `AXLE_API_URL={BASE_URL}` (or `AxleClient(url=\"{BASE_URL}\")`).\n\n")
    return "## Python API\n\n" + note + "```python\n" + text + "\n```\n"


def response_section(tool: dict) -> str:
    return "## Example Response\n\n```json\n" + tool.get("example_response", "{}") + "\n```\n"


def cli_section(name: str, tool: dict) -> str:
    examples = tool.get("cli_examples", [])
    if not examples:
        return ""
    body = "\n".join(e.replace("lean-4.28.0", "lean-4.33.0").replace("lean-4.25.1", "lean-4.33.0") for e in examples)
    return (f"## CLI\n\nWith the `axle` CLI (`pip install axiom-axle`) pointed at this server "
            f"(`export AXLE_API_URL={BASE_URL}`):\n\n```bash\n" + body + "\n```\n")


def page(name: str, tool: dict) -> str:
    parts = [f"# {name}", ""]
    if tool.get("deprecated"):
        parts += ["!!! warning \"Deprecated\"", indent(tool["deprecated"]), ""]
    parts += [tool.get("details", tool.get("description", "")), ""]
    sections = tool.get("sections") or {}
    builtins = {
        "__inputs__": lambda: inputs_section(tool),
        "__outputs__": lambda: outputs_section(tool),
        "__python__": lambda: python_section(tool),
        "__cli__": lambda: cli_section(name, tool),
        "__http__": lambda: http_section(name, tool),
        "__response__": lambda: response_section(tool),
    }
    has_builtin = any(key in builtins for key in sections)
    if not has_builtin:
        for title, text in sections.items():
            parts += [f"## {title}", "", text, ""]
        for key in ("__inputs__", "__outputs__", "__python__", "__cli__", "__http__", "__response__"):
            parts += [builtins[key](), ""]
    else:
        for key, text in sections.items():
            if key in builtins:
                parts += [builtins[key](), ""]
            else:
                parts += [f"## {key}", "", text, ""]
    text = "\n".join(parts)
    text = text.replace("https://axle.axiommath.ai/v1/docs/tools/", "").replace("https://axle.axiommath.ai", BASE_URL)
    # Links such as (verify_proof.md) stay relative; collapse runs of blank lines.
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, tool in TOOLS.items():
        (OUT / f"{name}.md").write_text(page(name, tool))
    print(f"wrote {len(TOOLS)} tool pages to {OUT}")


if __name__ == "__main__":
    main()
