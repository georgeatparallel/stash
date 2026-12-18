import hashlib
import unittest

from stash_source_parallel.pages import fetched_pages, filename, page_id


class FilenameTest(unittest.TestCase):
    def test_default_documents_expose_the_topic(self):
        for path, topic in [
            ("sources/mcp/index.md", "mcp"),
            ("reference/plugin-protocol/index.html", "plugin-protocol"),
            ("docs/usage/INDEX.HTM", "usage"),
            ("guides/setup/README.md", "setup"),
        ]:
            with self.subTest(path=path):
                url = f"https://docs.example.org/{path}"
                digest = hashlib.sha256(url.encode()).hexdigest()[:16]
                self.assertEqual(filename(url), f"docs-example-org-{topic}-{digest}.md")

    def test_root_documents_remain_distinct(self):
        paths = ["", "/", "/index.md", "/index.html", "/README.md"]
        names = {filename("https://example.org" + path) for path in paths}
        self.assertEqual(len(names), len(paths))
        for name in names:
            self.assertRegex(name, r"^example-org-home-[a-f0-9]{16}\.md$")

    def test_fragment_removal_preserves_the_exact_url_prefix(self):
        for url in ("HTTPS://example.org/a", "https://example.org/a?"):
            with self.subTest(url=url):
                self.assertEqual(page_id(url + "#section"), url)
                self.assertEqual(page_id(url), url)

    def test_readable_slug_keeps_original_url_identity(self):
        url = "https://docs.example.org/api/index.md?version=2"
        row = {"url": url + "#chapter", "full_content": "Text"}
        record = next(fetched_pages({"results": [row]}))
        self.assertEqual(record.id, url)
        self.assertIn(f"Source: {url}\n", record.body)
        self.assertEqual(record.name, filename(url))
        self.assertNotEqual(record.name, filename(url.replace("version=2", "version=1")))
        self.assertEqual(
            filename("https://strandsagents.com/docs/user-guide/stash/sources/mcp"),
            "strandsagents-com-mcp-58b99aacf080ee12.md",
        )
