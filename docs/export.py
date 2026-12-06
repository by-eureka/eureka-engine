#!/usr/bin/env python3
"""Export the gateway's linked documentation for offline reading or static hosting."""
import argparse
import html
import json
from pathlib import Path
import os
import re
import sys
from urllib.parse import urljoin, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gateway.docs import Docs


def export(destination):
    site = Docs(ROOT / "docs", "offline")
    pages = site.listing(with_markdown=True)
    prefix = "/v1/docs/"
    paths = {p["html_url"]: Path(p["slug"] + ".html") for p in pages["pages"]}
    paths[prefix] = paths[prefix.rstrip("/")] = Path("index.html")
    destination.mkdir(parents=True, exist_ok=True)
    paths["/v1/tools"] = Path("tools.json")
    (destination / "tools.json").write_bytes((ROOT / "gateway/tools.json").read_bytes())
    for filename, include_markdown in (("pages.json", False), ("all.json", True)):
        records = []
        for page in pages["pages"]:
            record = {key: value for key, value in page.items() if include_markdown or key != "markdown"}
            record["html_url"] = paths[page["html_url"]].as_posix()
            records.append(record)
        paths[prefix + filename] = Path(filename)
        manifest = {"version": pages["version"], "pages": records}
        (destination / filename).write_text(json.dumps(manifest, ensure_ascii=False) + "\n")
    for page in pages["pages"]:
        raw = "raw/" + page["slug"] + ".md"
        paths[prefix + raw] = Path(raw)
        f = destination / raw
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(page["markdown"])

    for page in pages["pages"]:
        loc = paths[page["html_url"]]
        def relative(match):
            href = html.unescape(match[1])
            url = urlsplit(urljoin("https://offline.invalid"+page["html_url"], href))
            if url.netloc not in ("offline.invalid", "by-eureka.org") or url.path not in paths:
                return match[0]
            path = paths[url.path]
            target = urlunsplit(("", "", os.path.relpath(path, loc.parent), url.query, url.fragment))
            return f'href="{html.escape(target, quote=True)}"'
        doc = re.sub(r'href="([^"]+)"', relative, site.page_html(page["slug"]))
        out = destination / loc
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(doc)
    print(f"Wrote {len(pages['pages'])} guides. Open {destination / 'index.html'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    export(parser.parse_args().directory)
