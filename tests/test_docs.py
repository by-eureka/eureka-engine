"""Verify the generated guide collection as a reader following its links."""
from html.parser import HTMLParser
import ast
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from gateway.docs import Docs
from docs.export import export
from docs.examples.prepare_self_host import prepare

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
    def test_refresh_self_hosted_workers(self):
        with tempfile.TemporaryDirectory() as tmp, patch("docs.examples.prepare_self_host.subprocess.run") as pull:
            state = Path(tmp) / "state"
            prepare(state, ["lean-4.35.0"])
            path = state / "environments.json"
            initial = path.read_bytes()
            secret = (state / "admin.token").read_bytes()
            self.assertEqual((state / "admin.token").stat().st_mode & 0o777, 0o600)
            first = json.loads(initial)["environments"][0]
            release = json.loads((ROOT / "docs/image-releases.json").read_text())["lean-4.35.0"]
            self.assertEqual(first["image"], "debganguly/eureka-engine@" + release["index_digest"])
            self.assertEqual(first["warm"], 0)
            pull.assert_called_once()
            self.assertEqual(pull.call_args.args[0][-1], first["image"])
            pull.side_effect = [None, subprocess.CalledProcessError(1, "docker pull")]
            with self.assertRaises(subprocess.CalledProcessError):
                prepare(state, ["lean-4.35.0", "lean-4.28.0"])
            self.assertEqual(path.read_bytes(), initial)
            pull.side_effect = None
            prepare(state, ["lean-4.35.0", "lean-4.28.0"])
            self.assertEqual([e["name"] for e in json.loads(path.read_text())["environments"]],
                             ["lean-4.35.0", "lean-4.28.0"])
            self.assertEqual((state / "admin.token").read_bytes(), secret)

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
            self.assertIn("tools.json", links)
            self.assertEqual((destination / "tools.json").read_bytes(), (ROOT / "gateway/tools.json").read_bytes())

    def test_tool_client_examples_match_http(self):
        tools = json.loads((ROOT / "gateway/tools.json").read_text())
        quickstart = (ROOT / "docs/setup/quickstart.md").read_text()
        first_request = json.loads(shlex.split(re.search(r"^  -d (.+?) \|$", quickstart, re.M)[1])[0])
        environment = first_request["environment"]
        install = (ROOT / "docs/setup/installation.md").read_text()
        self.assertIn(f'prepare_self_host.py --state-dir "$STATE" {environment}\n', install)
        for name in tools:
            with self.subTest(tool=name):
                page = (ROOT / "docs/tools" / f"{name}.md").read_text()
                python = re.search(r"^```python\n(.*?)^```", page, re.M | re.S)[1]
                http = page.split("## HTTP API\n", 1)[1]
                self.assertIn(f'"$AXLE_API_URL/api/v1/{name}"', tools[name]["http_example"])
                self.assertIn(tools[name]["http_example"].split("\n\n")[0], http)
                command = re.search(r"^```bash\n(.*?)^```", http, re.M | re.S)[1]
                words = shlex.split(command)
                payload = json.loads(words[words.index("-d") + 1])
                self.assertEqual(payload["environment"], environment)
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
                if url.netloc != "local.test" or url.path in (root+"pages.json", root+"all.json", "/v1/tools"):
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
                    sizes = releases[name].get("compressed_layer_bytes", {})
                    for platform, size in sizes.items():
                        self.assertIn(platform, releases[name]["platforms"])
                        self.assertGreater(size, 0)
                        value = f"{size / 1024**3:.1f} GiB (`{platform}`)"
                        self.assertIn(value, row)
                        self.assertIn(value, page)
