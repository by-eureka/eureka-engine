"""Verify the generated guide collection as a reader following its links."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest
from urllib.parse import urljoin, urlsplit

from gateway.docs import Docs

ROOT = Path(__file__).resolve().parents[1]


class Links(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.links = []
        self.ids = set()
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "a" and "href" in fields:
            self.links.append(fields["href"])
        if "id" in fields:
            self.ids.add(fields["id"])


class Documentation(unittest.TestCase):
    def test_links(self):
        docs = Docs(ROOT / "docs", "test")
        parsed = {p["html_url"]:Links(docs.page_html(p["slug"])) for p in docs.pages()}
        root = "/v1/docs/"
        parsed[root] = Links(docs.index_html())
        for path, page in parsed.items():
            for href in page.links:
                url = urlsplit(urljoin("https://local.test"+path, href))
                if url.netloc != "local.test" or url.path in (root+"pages.json", root+"all.json"):
                    continue
                with self.subTest(page=path, link=href):
                    if url.path.startswith(root+"raw/"):
                        self.assertIsNotNone(docs.markdown(url.path[len(root+"raw/"):-3]))
                    else:
                        self.assertIn(url.path, parsed)
                        if url.fragment:
                            self.assertIn(url.fragment, parsed[url.path].ids)

    def test_each_environment(self):
        docs = Docs(ROOT / "docs", "test")
        envs = json.loads((ROOT/"environments.json").read_text())["environments"]
        releases = json.loads((ROOT/"docs/image-releases.json").read_text())
        directory = docs.markdown("environments/index")
        for env in envs:
            name = env["name"]
            with self.subTest(environment=name):
                self.assertIn(f"]({name}.md)", directory)
                page = docs.markdown("environments/"+name)
                request = json.loads(re.search(r"  -d '(.+)'", page)[1])
                self.assertEqual(request["environment"], name)
                self.assertEqual(re.search(r"```lean\n(.*?)\n```", page, re.S)[1], request["content"])
                self.assertTrue(request["content"].startswith(env["imports"]+"\n\n"))
                if name in releases:
                    self.assertIn("debganguly/eureka-engine@"+releases[name]["index_digest"], page)
