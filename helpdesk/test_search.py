from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.handler import is_valid_http_method
from frappe.tests.utils import FrappeTestCase
from redis.exceptions import ResponseError

from helpdesk.search import (
    HIGHLIGHT_TAGS,
    HelpdeskSearch,
    Search,
    _build_index,
    _build_index_if_supported,
    build_index,
    build_index_if_not_exists,
    build_index_in_background,
    escape_snippet,
    strip_highlight_tags,
)
from helpdesk.test_utils import create_user, make_agent, role_checks_as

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


IN_PROGRESS = "helpdesk_search_indexing_in_progress"


class TestBuildIndex(FrappeTestCase):
    def setUp(self) -> None:
        frappe.set_user("Administrator")
        frappe.cache().set_value(IN_PROGRESS, False)
        # The index build is mocked: the test site's Redis may have no search module.
        patcher = mock.patch.object(HelpdeskSearch, "build_index")
        self.build = patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        frappe.set_user("Administrator")

    def test_plain_agent_cannot_rebuild_the_index(self) -> None:
        agent = make_agent("search_index_agent@test.com")
        with role_checks_as(agent), self.assertRaises(frappe.PermissionError):
            build_index()
        self.build.assert_not_called()

    def test_system_manager_can_rebuild_the_index(self) -> None:
        user = create_user("search_index_manager@test.com")
        user.add_roles("System Manager")
        with role_checks_as(user.name):
            build_index()
        self.build.assert_called_once()

    def test_endpoint_accepts_only_post(self) -> None:
        for method in ("GET", "PUT", "POST"):
            request = SimpleNamespace(method=method)
            with (
                self.subTest(method=method),
                mock.patch.object(frappe.local, "request", request, create=True),
            ):
                if method == "POST":
                    is_valid_http_method(build_index)
                else:
                    with self.assertRaises(frappe.PermissionError):
                        is_valid_http_method(build_index)

    def test_missing_index_is_built_without_a_role_check(self) -> None:
        agent = make_agent("search_index_scheduler@test.com")
        with (
            mock.patch.object(HelpdeskSearch, "index_exists", return_value=False),
            role_checks_as(agent),
        ):
            build_index_if_not_exists()
        self.build.assert_called_once()

    def test_index_build_skips_when_redisearch_is_missing(self) -> None:
        self.build.side_effect = ResponseError(
            "unknown command 'FT.CREATE', with args beginning with: 'helpdesk_idx'"
        )
        with mock.patch.object(HelpdeskSearch, "index_exists", return_value=False):
            build_index_if_not_exists()
        self.build.assert_called_once()
        self.assertFalse(frappe.cache().get_value(IN_PROGRESS))

    def test_index_build_reraises_other_redis_errors(self) -> None:
        self.build.side_effect = ResponseError("Index already exists")
        with (
            mock.patch.object(HelpdeskSearch, "index_exists", return_value=False),
            self.assertRaises(ResponseError),
        ):
            build_index_if_not_exists()
        self.assertFalse(frappe.cache().get_value(IN_PROGRESS))

    def test_background_build_enqueues_the_internal_builder(self) -> None:
        with mock.patch("frappe.enqueue") as enqueue:
            build_index_in_background()
        enqueue.assert_called_once_with(_build_index_if_supported, queue="long")

    def test_background_build_skips_when_redisearch_is_missing(self) -> None:
        self.build.side_effect = ResponseError("unknown command 'FT.CREATE'")
        _build_index_if_supported()
        self.build.assert_called_once()
        self.assertFalse(frappe.cache().get_value(IN_PROGRESS))

    def test_failed_build_clears_the_in_progress_flag(self) -> None:
        self.build.side_effect = RuntimeError("index unavailable")
        with self.assertRaises(RuntimeError):
            _build_index()
        self.assertFalse(frappe.cache().get_value(IN_PROGRESS))
