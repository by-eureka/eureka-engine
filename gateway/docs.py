"""The documentation pages served under /v1/docs, read from the markdown files in DOCS_DIR.

A page's slug is its path relative to DOCS_DIR without the .md suffix (setup/configuration),
its title the first `# ` heading. The directory is rescanned on every call: it is small, and
pages can be edited while the gateway runs.
"""

import html
import re
from pathlib import Path


class Docs:
    def __init__(self, root: Path, version: str):
        self.root = root
        self.version = version

    def pages(self) -> list[dict]:
        pages = []
        for path in sorted(self.root.rglob("*.md")) if self.root.is_dir() else []:
            slug = path.relative_to(self.root).with_suffix("").as_posix()
            pages.append({"slug": slug, "title": _title(path.read_text(errors="replace"), slug),
                          "html_url": f"/v1/docs/{slug}"})
        return pages

    def listing(self, with_markdown: bool) -> dict:
        pages = self.pages()
        if with_markdown:
            for page in pages:
                page["markdown"] = self.markdown(page["slug"])
        return {"version": self.version, "pages": pages}

    def markdown(self, slug: str) -> str | None:
        """The page's markdown, or None if there is no such page (or the slug escapes DOCS_DIR)."""
        path = (self.root / f"{slug}.md").resolve()
        if not path.is_relative_to(self.root.resolve()) or not path.is_file():
            return None
        return path.read_text(errors="replace")

    def index_html(self) -> str:
        items = "".join(f'<li><a href="{html.escape(p["html_url"])}">{html.escape(p["title"])}</a>'
                        f' <small>(<a href="/v1/docs/raw/{html.escape(p["slug"])}.md">markdown</a>)</small></li>\n'
                        for p in self.pages())
        return _page("Eureka Engine documentation",
                     f"<h1>Eureka Engine documentation</h1>\n<p>Version {html.escape(self.version)}. "
                     f'Machine-readable: <a href="/v1/docs/pages.json">pages.json</a>, '
                     f'<a href="/v1/docs/all.json">all.json</a>.</p>\n<ul>\n{items}</ul>')

    def page_html(self, slug: str) -> str | None:
        markdown = self.markdown(slug)
        if markdown is None:
            return None
        depth = slug.count("/")
        return _page(_title(markdown, slug), f'<p><a href="/v1/docs/">All pages</a> · '
                                             f'<a href="/v1/docs/raw/{html.escape(slug)}.md">markdown</a></p>\n'
                                             + render_markdown(markdown, depth))


def render_markdown(text: str, depth: int = 0) -> str:
    """A small Markdown renderer for the docs: headings, paragraphs, lists, tables, fenced and
    inline code, bold, italic, links, blockquotes, and mkdocs' `???`/`!!!` admonitions (rendered
    as collapsible blocks). Relative `x.md` links point at the sibling page."""
    out: list[str] = []
    lines = text.splitlines()
    i = 0
    para: list[str] = []

    def flush():
        if para:
            out.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            i += 1
            code = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
            i += 1
            continue
        m = re.match(r"^(\?\?\?|!!!)\+? +(\w+)? *\"(.*)\"\s*$", stripped) or re.match(r"^(\?\?\?|!!!)\+? +\"(.*)\"\s*$", stripped)
        if m:
            flush()
            title = m.groups()[-1]
            kind = m.group(1)
            i += 1
            body = []
            while i < len(lines) and (lines[i].startswith("    ") or not lines[i].strip()):
                body.append(lines[i][4:] if lines[i].startswith("    ") else "")
                i += 1
            while body and not body[-1].strip():
                body.pop()
            inner = render_markdown("\n".join(body), depth)
            if kind == "!!!":
                out.append(f'<aside class="note"><strong>{_inline(title)}</strong>{inner}</aside>')
            else:
                out.append(f'<details><summary>{_inline(title)}</summary>{inner}</details>')
            continue
        if stripped.startswith("#"):
            flush()
            level = len(stripped) - len(stripped.lstrip("#"))
            out.append(f"<h{level}>{_inline(stripped[level:].strip())}</h{level}>")
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-+", lines[i + 1].strip()):
            flush()
            header = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in header) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")
            continue
        if re.match(r"^(\d+\.|[-*]) ", stripped):
            flush()
            ordered = stripped[0].isdigit()
            items = []
            while i < len(lines) and re.match(r"^(\d+\.|[-*]) ", lines[i].strip()):
                item = re.sub(r"^(\d+\.|[-*]) ", "", lines[i].strip())
                i += 1
                while i < len(lines) and lines[i].startswith("  ") and lines[i].strip() and not re.match(r"^(\d+\.|[-*]) ", lines[i].strip()):
                    item += " " + lines[i].strip()
                    i += 1
                items.append(f"<li>{_inline(item)}</li>")
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        if stripped.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            out.append(f"<blockquote>{_inline(' '.join(quote))}</blockquote>")
            continue
        if not stripped:
            flush()
            i += 1
            continue
        para.append(stripped)
        i += 1
    flush()
    return "\n".join(out)


def _inline(text: str) -> str:
    """Escape, then inline code, bold, italic and links."""
    parts = re.split(r"(`[^`]*`)", text)
    rendered = []
    for part in parts:
        if part.startswith("`") and part.endswith("`") and len(part) >= 2:
            rendered.append(f"<code>{html.escape(part[1:-1])}</code>")
            continue
        piece = html.escape(part)
        piece = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", piece)
        piece = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", piece)
        piece = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", _link, piece)
        rendered.append(piece)
    return "".join(rendered)


def _link(m: "re.Match[str]") -> str:
    label, target = m.group(1), m.group(2)
    if target.endswith(".md") or ".md#" in target:
        target = target.replace(".md", "")
    return f'<a href="{target}">{label}</a>'


def _title(markdown: str, fallback: str) -> str:
    for line in markdown.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def _page(title: str, body: str) -> str:
    return ("<!doctype html>\n<html><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(title)}</title>"
            "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:50em;margin:2em auto;padding:0 1em;color:#222}"
            "pre{white-space:pre-wrap;word-wrap:break-word;background:#f4f4f6;padding:.75em;border-radius:6px}"
            "code{background:#f4f4f6;padding:0 .2em;border-radius:3px}pre code{background:none;padding:0}"
            "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.3em .6em;text-align:left}"
            "details{border:1px solid #ddd;border-radius:6px;padding:.4em .8em;margin:.5em 0}summary{cursor:pointer}"
            "aside.note{border-left:4px solid #c9a227;padding:.2em .8em;margin:.5em 0;background:#fbf7e8}"
            "a{color:#1a5fb4}@media(prefers-color-scheme:dark){body{background:#17171a;color:#ddd}"
            "pre,code{background:#26262b}td,th{border-color:#444}details{border-color:#444}aside.note{background:#2b2715}a{color:#8ab4f8}}"
            "</style></head>\n"
            f"<body>\n{body}\n</body></html>\n")
