"""Test the Markdown and navigation that the gateway serves to readers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from gateway.docs import Docs, render_markdown


class DocumentationPages(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.docs = Docs(self.root, "fixture-version")

    def write(self, slug, content):
        path = self.root / (slug + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def test_page_titles_skip_fenced_examples_and_fall_back_to_the_slug(self):
        self.write("guides/shell", "```sh\n# example command\n```\n\n# Local & remote\n")
        self.write("guides/example", "```sh\n# shell comment\n")
        self.assertEqual([(p["slug"], p["title"]) for p in self.docs.pages()],
                         [("guides/example", "guides/example"), ("guides/shell", "Local & remote")])
        self.assertIn("<title>Local &amp; remote", self.docs.page_html("guides/shell"))

    def test_navigation_links_the_current_page_and_keeps_other_sections_reachable(self):
        for slug in ("index", "guides/verify", "setup/troubleshooting", "tools/check", "environments/core", "other"):
            self.write(slug, "# " + slug)
        page = self.docs.page_html("tools/check")
        self.assertEqual(page.count('aria-current="page"'), 1)
        self.assertIn('<a href="/v1/docs/tools/check" aria-current="page">tools/check</a>', page)
        self.assertIn('<details open><summary>Tool reference</summary>', page)
        self.assertIn('<details><summary>Troubleshooting</summary>', page)
        self.assertIn('<a href="/v1/docs/other">other</a>', page)
        self.assertIn('href="/v1/docs/raw/tools/check.md"', page)
        self.assertIn('<h1 id="index">index</h1>', self.docs.index_html())

    def test_empty_directory_and_live_edits_are_reflected_in_the_next_listing(self):
        missing = Docs(self.root / "uncreated", "fixture-version")
        self.assertEqual(missing.listing(True), {"version": "fixture-version", "pages": []})
        self.assertIn("<h1>Eureka Engine documentation</h1>", missing.index_html())
        self.assertIsNone(missing.markdown("guide"))
        self.assertIsNone(missing.page_html("guide"))
        path = self.write("guide", "# First")
        self.assertEqual(self.docs.listing(False)["pages"],
                         [{"slug": "guide", "title": "First", "html_url": "/v1/docs/guide"}])
        path.write_text("# Second")
        self.assertEqual(self.docs.listing(True)["pages"][0]["markdown"], "# Second")
        path.unlink()
        self.assertEqual(self.docs.pages(), [])


class MarkdownRendering(TestCase):
    def test_numbered_steps_and_following_bullets_keep_their_own_list_type(self):
        source = "1. Install\n2. Run\n   the example\n- Linux\n* macOS\n1. Verify"
        self.assertEqual(render_markdown(source).splitlines(),
                         ["<ol><li>Install</li><li>Run the example</li></ol>",
                          "<ul><li>Linux</li><li>macOS</li></ul>", "<ol><li>Verify</li></ol>"])

    def test_a_reader_can_follow_relative_and_absolute_links_and_copy_code_literally(self):
        text = ("## Read & run\n\n[**Guide**](setup/quickstart.md#linux) [API](https://example.org/a.md) "
                "[contact](mailto:docs@example.org) [archive](ftp://example.org/a)\n\n"
                "Copy `a < b` or *type it*.\n\n```lean\nexample := a < b\n```")
        rendered = render_markdown(text)
        for fragment in ('<h2 id="read-run">Read &amp; run</h2>',
                         '<a href="setup/quickstart#linux"><strong>Guide</strong></a>',
                         '<a href="https://example.org/a.md">API</a>',
                         '<a href="mailto:docs@example.org">contact</a> archive',
                         'Copy <code>a &lt; b</code> or <em>type it</em>.',
                         '<pre><code>example := a &lt; b</code></pre>'):
            self.assertIn(fragment, rendered)

    def test_tables_quotes_and_callouts_preserve_their_structure(self):
        text = ('| Tool | Result |\n| --- | --- |\n| check | `okay` |\n\n'
                '> First\n> second line.\n\n??? note "Example"\n    Try it.\n\n'
                '!!! "Read first"\n    Follow **both** steps.\n\nEnd.')
        rendered = render_markdown(text)
        for fragment in ('<th>Tool</th><th>Result</th>', '<td>check</td><td><code>okay</code></td>',
                         '<blockquote>First second line.</blockquote>',
                         '<details><summary>Example</summary><p>Try it.</p></details>',
                         '<aside class="note"><strong>Read first</strong><p>Follow <strong>both</strong> steps.</p></aside>',
                         '<p>End.</p>'):
            self.assertIn(fragment, rendered)
