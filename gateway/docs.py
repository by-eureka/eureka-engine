"""The documentation pages served under /v1/docs, read from the markdown files in DOCS_DIR.

A page's slug is its path relative to DOCS_DIR without the .md suffix (setup/configuration),
its title the first `# ` heading. The directory is rescanned on every call: it is small, and
pages can be edited while the gateway runs.
"""

import html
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
        return _page(_title(markdown, slug), f'<p><a href="/v1/docs/">All pages</a></p>\n'
                                             f"<pre>{html.escape(markdown)}</pre>")


def _title(markdown: str, fallback: str) -> str:
    for line in markdown.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def _page(title: str, body: str) -> str:
    return ("<!doctype html>\n<html><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(title)}</title>"
            "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:50em;margin:2em auto;padding:0 1em}"
            "pre{white-space:pre-wrap;word-wrap:break-word}</style></head>\n"
            f"<body>\n{body}\n</body></html>\n")
