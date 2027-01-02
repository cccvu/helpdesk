import json
from unittest import mock
from uuid import uuid4

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.extends import document
from helpdesk.patches import drop_markup_from_stored_html as patch
from helpdesk.test_utils import make_mention_html, make_ticket

ENCODED_IMG = "&lt;img src=x onerror=alert(1)&gt;"
PLANTED = (
    f'<p><span class="mention" data-id="a@b.c" data-value="{ENCODED_IMG}">@x</span>'
    f'<span class="mention">{ENCODED_IMG}</span></p>'
)


def escaped(text):
    return text.replace("<", chr(92) + "u003c").replace(">", chr(92) + "u003e")


class TestDropMarkupFromStoredHtml(FrappeTestCase):
    """Values stored before the sanitizer dropped markup from data-* attributes,
    mention text and JSON strings, written straight to the database as an
    older release would have stored them."""

    def setUp(self) -> None:
        # The patch commits each batch and a new ticket's notification mail
        # commits too; hold every commit so the rollback cleanup undoes the test.
        self.addCleanup(frappe.db.rollback)
        patcher = mock.patch.object(frappe.db, "commit")
        self.commit = patcher.start()
        self.addCleanup(patcher.stop)
        self.ticket = make_ticket(subject="patch test", description="<p>x</p>")
        self.mention = f"<p>{make_mention_html('a@b.c', 'Ann Lee')} hi</p>"
        self.comment = frappe.get_doc(
            {
                "doctype": "HD Ticket Comment",
                "reference_ticket": self.ticket.name,
                "content": self.mention,
            }
        ).insert(ignore_permissions=True)
        frappe.db.set_value(
            "HD Ticket", self.ticket.name, "description", PLANTED, update_modified=False
        )
        self.workspace = frappe.get_doc(
            {
                "doctype": "Workspace",
                "title": "Patch Test",
                "label": "Patch Test",
                "public": 1,
                "content": "[]",
            }
        ).insert(ignore_permissions=True)
        self.content = escaped(
            json.dumps(
                [
                    {
                        "id": "b",
                        "type": "paragraph",
                        "data": {"text": "<img src=x onerror=alert(1)>", "col": 12},
                    }
                ]
            )
        )
        frappe.db.set_value(
            "Workspace",
            self.workspace.name,
            "content",
            self.content,
            update_modified=False,
        )
        self.modified = frappe.db.get_value("HD Ticket", self.ticket.name, "modified")

    def run_patch(self):
        patch.execute()

    def test_planted_values_are_sanitized_and_real_mentions_kept(self) -> None:
        self.run_patch()
        description = frappe.db.get_value("HD Ticket", self.ticket.name, "description")
        self.assertNotIn("data-value", description)
        self.assertIn('<span class="mention" data-id="a@b.c">@x</span>', description)
        self.assertIn(f"<span>{ENCODED_IMG}</span>", description)
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "modified"),
            self.modified,
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket Comment", self.comment.name, "content"),
            self.mention,
        )
        content = frappe.db.get_value("Workspace", self.workspace.name, "content")
        self.assertNotIn("onerror", json.loads(content)[0]["data"]["text"])

    def test_a_second_run_changes_nothing(self) -> None:
        self.run_patch()
        first = frappe.db.get_value("HD Ticket", self.ticket.name, "description")
        with self.assertNoWrites():
            self.run_patch()
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "description"), first
        )

    def assertNoWrites(self):
        from unittest.mock import patch as mock_patch

        return mock_patch.object(
            patch,
            "write_if_unchanged",
            side_effect=AssertionError("the second run wrote a row"),
        )

    def test_other_shapes_and_fields_are_cleaned(self) -> None:
        # The class spelled with a character reference, a Comment (its own
        # sanitizer keeps mention markup), and a saved List Filter.
        encoded = f'<p><span class="&#109;ention">{ENCODED_IMG}</span></p>'
        frappe.db.set_value(
            "HD Ticket", self.ticket.name, "description", encoded, update_modified=False
        )
        comment = frappe.get_doc(
            {
                "doctype": "Comment",
                "comment_type": "Comment",
                "reference_doctype": "HD Ticket",
                "reference_name": self.ticket.name,
                "content": "<p>x</p>",
            }
        ).insert(ignore_permissions=True)
        frappe.db.set_value(
            "Comment", comment.name, "content", PLANTED, update_modified=False
        )
        list_filter = frappe.get_doc(
            {
                "doctype": "List Filter",
                "reference_doctype": "HD Ticket",
                "filter_name": "patch test",
                "filters": "[]",
            }
        ).insert(ignore_permissions=True)
        planted_filter = escaped(
            json.dumps([["HD Ticket", "<img onerror=x>", "=", "1"]])
        )
        frappe.db.set_value(
            "List Filter",
            list_filter.name,
            "filters",
            planted_filter,
            update_modified=False,
        )
        self.run_patch()
        self.assertNotIn(
            "&#109;ention",
            frappe.db.get_value("HD Ticket", self.ticket.name, "description"),
        )
        content = frappe.db.get_value("Comment", comment.name, "content")
        self.assertNotIn("data-value", content)
        self.assertNotIn(f'class="mention">{ENCODED_IMG}', content)
        filters = frappe.db.get_value("List Filter", list_filter.name, "filters")
        self.assertNotIn("onerror", json.loads(filters)[0][1])

    def test_quill_embed_classes_are_dropped(self) -> None:
        # Classes Quill makes an embed of, and a mention class joined by U+FEFF,
        # which Python's str.split() missed (issue 309).
        embeds = (
            '<p><img class="ql-video" src="https://example.com/v">before'
            '<span class="ql-formula">x</span>after</p>'
        )
        frappe.db.set_value(
            "HD Ticket", self.ticket.name, "description", embeds, update_modified=False
        )
        joined = make_ticket(subject="patch test 2", description="<p>y</p>")
        frappe.db.set_value(
            "HD Ticket",
            joined.name,
            "description",
            f'<p><span class="x\ufeffmention">{ENCODED_IMG}</span></p>',
            update_modified=False,
        )
        unrelated = '<p class="ql-align-center">about ql-video and mention</p>'
        other = make_ticket(subject="patch test 3", description=unrelated)
        other_modified = frappe.db.get_value("HD Ticket", other.name, "modified")
        self.run_patch()
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "description"),
            '<p><img src="https://example.com/v">before<span>x</span>after</p>',
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "modified"),
            self.modified,
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", joined.name, "description"),
            f'<p><span class="x">{ENCODED_IMG}</span></p>',
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", other.name, "description"), unrelated
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", other.name, "modified"), other_modified
        )
        with self.assertNoWrites():
            self.run_patch()

    def test_a_formula_class_alone_is_found(self) -> None:
        # Its only needle is the class name: the patch must look for every one.
        formula = '<p><span class="ql-formula">x</span></p>'
        self.assertEqual(
            [needle for needle in patch.NEEDLES if needle in formula], ["ql-formula"]
        )
        frappe.db.set_value(
            "HD Ticket", self.ticket.name, "description", formula, update_modified=False
        )
        self.run_patch()
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "description"),
            "<p><span>x</span></p>",
        )

    def test_quotes_the_earlier_sanitizer_rewrote_are_put_back(self) -> None:
        mangled = json.dumps(
            [
                {
                    "id": "h",
                    "type": "header",
                    "data": {
                        "text": "<span class='\"h4\"'><a href='\"/helpdesk\"'>Go</a></span>"
                    },
                }
            ]
        )
        frappe.db.set_value(
            "Workspace", self.workspace.name, "content", mangled, update_modified=False
        )
        self.run_patch()
        text = json.loads(
            frappe.db.get_value("Workspace", self.workspace.name, "content")
        )[0]["data"]["text"]
        self.assertEqual(text, '<span class="h4"><a href="/helpdesk">Go</a></span>')

    def test_a_value_too_deep_to_clean_is_left_and_named(self) -> None:
        deep = "[" * 40 + '"' + escaped("<img onerror=x>") + '"' + "]" * 40
        frappe.db.set_value(
            "Workspace", self.workspace.name, "content", deep, update_modified=False
        )
        self.run_patch()
        self.assertEqual(
            frappe.db.get_value("Workspace", self.workspace.name, "content"), deep
        )

    def test_a_value_past_a_markup_limit_is_left_and_named(self) -> None:
        with mock.patch.object(
            document, "MAX_MARKUP_LENGTH", len(PLANTED) - 1
        ), mock.patch("builtins.print") as printed:
            self.run_patch()
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "description"), PLANTED
        )
        printed.assert_any_call(
            f"Left HD Ticket {self.ticket.name}: its description can't be cleaned"
        )

    def test_covers_the_text_editor_fields(self) -> None:
        fields = patch.text_editor_fields()
        for field in (
            ("HD Ticket", "description"),
            ("HD Ticket Comment", "content"),
            ("HD Article", "content"),
            ("HD Saved Reply", "message"),
            ("Communication", "content"),
        ):
            self.assertIn(field, fields)

    def test_a_value_changed_meanwhile_is_kept(self) -> None:
        frappe.db.set_value(
            "HD Ticket",
            self.ticket.name,
            "description",
            "<p>edited</p>",
            update_modified=False,
        )
        written = patch.write_if_unchanged(
            "HD Ticket", "description", self.ticket.name, PLANTED, "<p>clean</p>"
        )
        self.assertEqual(written, 0)
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "description"),
            "<p>edited</p>",
        )

    def test_batches_cover_every_row(self) -> None:
        other = make_ticket(subject="patch test 2", description="<p>y</p>")
        frappe.db.set_value(
            "HD Ticket", other.name, "description", PLANTED, update_modified=False
        )
        size, patch.BATCH_SIZE = patch.BATCH_SIZE, 1
        try:
            self.run_patch()
        finally:
            patch.BATCH_SIZE = size
        for name in (self.ticket.name, other.name):
            self.assertNotIn(
                "data-value", frappe.db.get_value("HD Ticket", name, "description")
            )

    def test_each_batch_commits_once(self) -> None:
        needle = uuid4().hex
        for number in range(3):
            make_ticket(subject=f"batch {number}", description=f"<p>{needle}</p>")
        size, patch.BATCH_SIZE = patch.BATCH_SIZE, 2
        try:
            self.commit.reset_mock()
            patch.resanitize(
                "HD Ticket", "description", lambda value: None, needles=(needle,)
            )
        finally:
            patch.BATCH_SIZE = size
        self.assertEqual(self.commit.call_count, 2)
