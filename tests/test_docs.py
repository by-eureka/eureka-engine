"""Verify the generated guide collection as a reader following its links."""
from html.parser import HTMLParser
import ast
import json
from pathlib import Path
import re
import shlex
import tempfile
import unittest
from urllib.parse import urljoin, urlsplit

from gateway.docs import Docs
from docs.export import export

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
    def test_offline_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp)
            export(destination)
            manifest = json.loads((destination / "pages.json").read_text())["pages"]
            collection = json.loads((destination / "all.json").read_text())["pages"]
            metadata = [{key: value for key, value in page.items() if key != "markdown"} for page in collection]
            self.assertEqual(manifest, metadata)
            for page in collection:
                self.assertTrue((destination / page["html_url"]).is_file())
                raw = destination / "raw" / (page["slug"] + ".md")
                self.assertEqual(raw.read_text(), page["markdown"])
            links = Links((destination / "index.html").read_text()).links
            self.assertIn("pages.json", links)
            self.assertIn("all.json", links)
            self.assertIn("https://by-eureka.org/v1/tools", links)

    def test_tool_client_examples_match_http(self):
        tools = json.loads((ROOT / "gateway/tools.json").read_text())
        for name in tools:
            with self.subTest(tool=name):
                page = (ROOT / "docs/tools" / f"{name}.md").read_text()
                python = re.search(r"^```python\n(.*?)^```", page, re.M | re.S)[1]
                http = page.split("## HTTP API\n", 1)[1]
                payload = json.loads(re.search(r"-d '(.*?)'(?:\s*\||\s*$)", http, re.S)[1])
                calls = [n for n in ast.walk(ast.parse(python)) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Attribute) and n.func.attr == name]
                self.assertEqual(len(calls), 1)
                self.assertEqual({kw.arg: ast.literal_eval(kw.value) for kw in calls[0].keywords}, payload)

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
                request = json.loads(shlex.split(re.search(r"^  -d (.+)$", page, re.M)[1])[0])
                self.assertEqual(request["environment"], name)
                self.assertEqual(re.search(r"```lean\n(.*?)\n```", page, re.S)[1], request["content"])
                self.assertTrue(request["content"].startswith(env["imports"]+"\n\n"))
                if env["repo_url"]:
                    example = ROOT / "docs/examples" / f"{name}.lean"
                    self.assertEqual(request["content"], example.read_text().rstrip())
                if name in releases:
                    self.assertIn("debganguly/eureka-engine@"+releases[name]["index_digest"], page)
                    commit = releases[name]["mathlib_commit"]
                    row = next(line for line in directory.splitlines() if f"]({name}.md)" in line)
                    self.assertIn(f"[`{commit[:12]}`](https://github.com/leanprover-community/mathlib4/tree/{commit})", row)
