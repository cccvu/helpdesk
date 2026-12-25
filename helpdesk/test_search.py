from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.search import (
    HIGHLIGHT_TAGS,
    HelpdeskSearch,
    Search,
    escape_snippet,
    strip_highlight_tags,
)

START, END = HIGHLIGHT_TAGS


class TestSearchSnippet(FrappeTestCase):
    def test_text_is_escaped_and_matches_are_bold(self) -> None:
        for snippet, expected in {
            f"<img src=x onerror=alert(1) {START}lab{END}": (
                "&lt;img src=x onerror=alert(1) <b>lab</b>"
            ),
            f"&lt;script&gt; {START}lab{END}": "&amp;lt;script&amp;gt; <b>lab</b>",
            f'<script>"a"</script> {START}a{END}... {START}b{END}': (
                "&lt;script&gt;&quot;a&quot;&lt;/script&gt; <b>a</b>... <b>b</b>"
            ),
        }.items():
            with self.subTest(snippet=snippet):
                self.assertEqual(escape_snippet(snippet), expected)

    def test_search_escapes_the_highlighted_description(self) -> None:
        # Redis is mocked: the test site's Redis may have no search module.
        search = Search("test_idx", "test_doc", [])
        search.redis = mock.Mock()
        run = search.redis.ft.return_value.search
        run.return_value = frappe._dict(
            docs=[
                SimpleNamespace(
                    id="key:HD Article:1#heading",
                    payload=None,
                    description=f"<img src=x onerror=alert(1) {START}lab{END}",
                )
            ],
            total=1,
            duration=0,
        )
        result = search.search("lab", highlight=True)
        self.assertEqual(
            result.docs[0].description, "&lt;img src=x onerror=alert(1) <b>lab</b>"
        )
        args = run.call_args.args[0].get_args()
        highlight = args[args.index("HIGHLIGHT") :]
        self.assertEqual(
            highlight[: highlight.index("LIMIT")],
            ["HIGHLIGHT", "FIELDS", "1", "description", "TAGS", START, END],
        )


class TestIndexedText(FrappeTestCase):
    def test_highlight_characters_are_dropped_from_indexed_text(self) -> None:
        self.assertEqual(strip_highlight_tags(f"a{START}b{END}c{END}"), "abc")
        self.assertEqual(strip_highlight_tags(None), "")
        search = HelpdeskSearch()
        article = frappe._dict(
            doctype="HD Article",
            name="1#heading",
            title="Title",
            content=f"<p>{END}lab{START} notes</p>",
            headings="heading",
            modified=None,
        )
        with mock.patch.object(search, "add_document") as add:
            search.index_doc(article)
        description = add.call_args.args[1]["description"]
        self.assertEqual(description, "lab notes")
        self.assertEqual(escape_snippet(description), "lab notes")
