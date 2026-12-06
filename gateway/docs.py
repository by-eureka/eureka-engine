"""The documentation pages served under /v1/docs, read from the markdown files in DOCS_DIR.

A page's slug is its path relative to DOCS_DIR without the .md suffix (setup/configuration),
its title the first `# ` heading. The directory is rescanned on every call: it is small, and
pages can be edited while the gateway runs.
"""

import html
import re
from urllib.parse import urlsplit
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
        home = self.markdown("index")
        intro = render_markdown(home) if home else "<h1>Eureka Engine documentation</h1>"
        return _page("Eureka Engine documentation", intro + '<details><summary>All documentation pages</summary><ul>'
                     + items + '</ul></details><p><a href="/v1/docs/pages.json">Page manifest</a> · '
                     '<a href="/v1/docs/all.json">All pages as Markdown in JSON</a></p>')

    def page_html(self, slug: str) -> str | None:
        markdown = self.markdown(slug)
        if markdown is None:
            return None
        title = _title(markdown, slug)
        links = []
        remaining = {p["slug"]:p for p in self.pages()}
        task_guides = sorted(k for k in remaining if k.startswith("guides/"))
        sections = [
            ("Get started", ["index", "setup/quickstart", "setup/installation", "setup/docker", "environments/index"]),
            ("Guides", [*task_guides, "setup/python-api", "setup/cli-reference", "setup/configuration"]),
            ("Troubleshooting", ["setup/troubleshooting", "tools/troubleshooting"]),
        ]
        sections.extend((label, sorted(k for k in remaining if k.startswith(prefix) and k != "environments/index"))
                        for label, prefix in [("Version guides", "environments/"), ("Tool reference", "tools/")])
        for label, slugs in sections:
            group = [remaining.pop(k) for k in slugs if k in remaining]
            if group:
                current = any(p["slug"] == slug for p in group)
                items = "".join(_nav_link(p, slug) for p in group)
                opened = current or label in ("Get started", "Guides")
                links.append(f'<details{" open" if opened else ""}><summary>{label}</summary>{items}</details>')
        links.extend(_nav_link(p, slug) for p in remaining.values())
        raw = f'/v1/docs/raw/{html.escape(slug, quote=True)}.md'
        body = (f'<div class="layout"><nav aria-label="Documentation pages">{"".join(links)}</nav>'
                f'<main>{render_markdown(markdown)}<footer><a href="{raw}">View Markdown</a></footer></main></div>')
        return _page(title, body)


def _nav_link(page: dict, slug: str) -> str:
    current = ' aria-current="page"' if page["slug"] == slug else ""
    return f'<a href="{html.escape(page["html_url"], quote=True)}"{current}>{html.escape(page["title"])}</a>'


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
            heading = stripped[level:].strip()
            anchor = re.sub(r"[\s_]+", "-", re.sub(r"[^\w\s-]", "", heading.lower()).strip())
            out.append(f'<h{level} id="{html.escape(anchor)}">{_inline(heading)}</h{level}>')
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
            marker = r"^\d+\. " if ordered else r"^[-*] "
            items = []
            while i < len(lines) and re.match(marker, lines[i].strip()):
                item = re.sub(marker, "", lines[i].strip())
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
    output = []
    end = 0
    for match in re.finditer(r"`([^`]*)`|\[([^\]]+)\]\(([^)\s]+)\)", text):
        output.append(_emphasis(text[end:match.start()]))
        code, label, target = match.groups()
        if code is not None:
            output.append(f"<code>{html.escape(code)}</code>")
        else:
            url = urlsplit(target)
            scheme = url.scheme.lower()
            if scheme in ("https", "http", "mailto") or (not scheme and not target.startswith("//")):
                if not scheme and url.path.endswith(".md") and not url.path.startswith("/v1/docs/raw/"):
                    target = url._replace(path=url.path[:-3]).geturl()
                output.append(f'<a href="{html.escape(target, quote=True)}">{_inline(label)}</a>')
            else:
                output.append(_inline(label))
        end = match.end()
    output.append(_emphasis(text[end:]))
    return "".join(output)


def _emphasis(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(text))
    return re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", text)


def _title(markdown: str, fallback: str) -> str:
    fenced = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("# "):
            return line[2:].strip()
    return fallback


def _page(title: str, body: str) -> str:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)} · Eureka Engine</title><style>{STYLE}</style></head>'
            f'<body><header><a href="/v1/docs/index">Eureka Engine</a><span>Documentation</span></header>'
            f'{body}</body></html>')


STYLE = """
:root {color-scheme:light dark;--paper:#fff;--ink:#19252a;--muted:#455b62;--line:#dce4e6;--panel:#f3f7f7;--link:#076371}
@media(prefers-color-scheme:dark){:root{--paper:#11191c;--ink:#eaf2f3;--muted:#b2c3c6;--line:#324246;--panel:#1c292d;--link:#8bd4db}}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.65 Inter,system-ui,sans-serif}
body>header{display:flex;align-items:center;gap:1.25rem;padding:.85rem clamp(1rem,4vw,4rem);border-bottom:1px solid var(--line);font-size:.88rem}
header a{font-weight:700;text-decoration:none;color:var(--ink)}header span,summary,footer{color:var(--muted)}
.layout{display:grid;grid-template-columns:minmax(12rem,16rem) minmax(0,50rem);gap:clamp(1.5rem,5vw,5rem);max-width:82rem;margin:auto;padding:2rem clamp(1rem,4vw,4rem)}
body>h1,body>p,body>ul,body>h2,body>table,body>details{max-width:54rem;margin-inline:auto;padding-inline:1rem}
nav{align-self:start;position:sticky;top:1rem;max-height:calc(100vh - 2rem);overflow:auto;font-size:.88rem}
nav details{padding:0;border:0;background:none}nav summary{font-weight:650;padding:.3rem 0}nav a{display:block;text-decoration:none;color:var(--muted);padding:.15rem .75rem}
nav a[aria-current],nav a:hover{color:var(--link);background:var(--panel)}a{color:var(--link);text-underline-offset:3px;overflow-wrap:anywhere}
main{min-width:0}h1{font-size:clamp(1.9rem,4vw,2.7rem);line-height:1.13;letter-spacing:-.035em;margin:.3rem 0 1.25rem}
h2{font-size:1.35rem;margin:2rem 0 .65rem;border-top:1px solid var(--line);padding-top:1rem}h3{font-size:1.1rem}
code,pre{font-family:ui-monospace,monospace}code{font-size:.88em;background:var(--panel);padding:.1em .25em;border-radius:.2em}
pre{background:var(--panel);padding:1rem;border:1px solid var(--line);border-radius:.5rem;overflow:auto}pre code{padding:0}
table{width:100%;border-collapse:collapse;font-size:.9rem}th,td{padding:.45rem .65rem;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
td code{overflow-wrap:anywhere}main details,aside.note{border:1px solid var(--line);border-radius:.4rem;padding:.4rem .8rem;margin:.6rem 0}
summary{cursor:pointer}footer{margin:2rem 0;border-top:1px solid var(--line);padding:1rem 0;font-size:.85rem}
@media(max-width:760px){.layout{display:flex;flex-direction:column-reverse;padding-top:1rem}nav{width:100%;position:static;max-height:none}body>header{position:static}table{display:block;overflow:auto}}
"""
