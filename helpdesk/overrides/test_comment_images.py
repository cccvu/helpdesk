import re
from unittest.mock import patch

import frappe
import frappe.core.doctype.file.utils as file_utils
import frappe.desk.form.utils as form_utils
from frappe.tests.utils import FrappeTestCase

from helpdesk.overrides.comment_images import (
    MAX_COMMENT_HTML_LENGTH,
    CommentTooLongError,
    bound_comment_images,
)
from helpdesk.test_utils import make_data_uri_image_html

INSTALLER = "helpdesk.overrides.comment_images.bound_comment_images"


def image_scans(spy) -> list:
    """The spy's re.sub calls that are the data-URI image scan."""
    return [c for c in spy.sub.call_args_list if "data:" in c.args[0]]


class TestBoundCommentImages(FrappeTestCase):
    """Comment content past the limit is refused before Frappe's data-URI
    image scan runs; content at the limit still has its images extracted."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.addCleanup(
            setattr,
            form_utils,
            "extract_images_from_html",
            form_utils.extract_images_from_html,
        )
        bound_comment_images()
        self.todo = frappe.get_doc(
            {"doctype": "ToDo", "description": "Comment image bound"}
        ).insert()
        self.addCleanup(self.delete_todo, self.todo.name)

    def delete_todo(self, name: str):
        frappe.set_user("Administrator")
        for file in frappe.get_all(
            "File",
            {"attached_to_doctype": "ToDo", "attached_to_name": name},
            pluck="name",
        ):
            frappe.delete_doc("File", file, force=True, ignore_permissions=True)
        for comment in self.comments():
            frappe.delete_doc("Comment", comment, force=True, ignore_permissions=True)
        frappe.delete_doc("ToDo", name, force=True, ignore_permissions=True)

    def comments(self) -> list[str]:
        return frappe.get_all(
            "Comment",
            {
                "reference_doctype": "ToDo",
                "reference_name": self.todo.name,
                "comment_type": "Comment",
            },
            pluck="name",
        )

    def files(self) -> list[str]:
        return frappe.get_all(
            "File",
            {"attached_to_doctype": "ToDo", "attached_to_name": self.todo.name},
            pluck="file_url",
        )

    def add_comment(self, content: str):
        return form_utils.add_comment(
            "ToDo", self.todo.name, content, "Administrator", "Administrator"
        )

    def assert_images_extracted(self, content: str):
        files = self.files()
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].startswith("/private/files/"))
        self.assertNotIn("data:", content)
        self.assertIn(files[0], content)

    def test_installer_is_idempotent(self):
        installed = form_utils.extract_images_from_html
        bound_comment_images()
        self.assertIs(form_utils.extract_images_from_html, installed)
        self.assertIs(installed.__wrapped__, file_utils.extract_images_from_html)
        self.assertIn(INSTALLER, frappe.get_hooks("before_request"))

    def test_add_comment_refuses_content_past_the_limit(self):
        before = len(self.comments())
        with patch.object(file_utils, "re", wraps=re) as spy:
            with self.assertRaises(CommentTooLongError):
                self.add_comment(make_data_uri_image_html(MAX_COMMENT_HTML_LENGTH + 1))
        spy.sub.assert_not_called()
        self.assertEqual(len(self.comments()), before)
        self.assertEqual(self.files(), [])

    def test_add_comment_extracts_images_at_the_limit(self):
        with patch.object(file_utils, "re", wraps=re) as spy:
            comment = self.add_comment(
                make_data_uri_image_html(MAX_COMMENT_HTML_LENGTH)
            )
        self.assertEqual(len(image_scans(spy)), 1)
        self.assert_images_extracted(
            frappe.db.get_value("Comment", comment.name, "content")
        )

    def test_update_comment_refuses_content_past_the_limit(self):
        comment = self.add_comment("<p>Short</p>")
        with patch.object(file_utils, "re", wraps=re) as spy:
            with self.assertRaises(CommentTooLongError):
                form_utils.update_comment(
                    comment.name, make_data_uri_image_html(MAX_COMMENT_HTML_LENGTH + 1)
                )
        spy.sub.assert_not_called()
        self.assertEqual(
            frappe.db.get_value("Comment", comment.name, "content"), "<p>Short</p>"
        )
        self.assertEqual(self.files(), [])

    def test_update_comment_extracts_images_at_the_limit(self):
        comment = self.add_comment("<p>Short</p>")
        with patch.object(file_utils, "re", wraps=re) as spy:
            form_utils.update_comment(
                comment.name, make_data_uri_image_html(MAX_COMMENT_HTML_LENGTH)
            )
        self.assertEqual(len(image_scans(spy)), 1)
        self.assert_images_extracted(
            frappe.db.get_value("Comment", comment.name, "content")
        )

    def test_refusal_names_the_limit_without_the_content(self):
        sentinel = "comment-sentinel-7f3a"
        content = sentinel * (MAX_COMMENT_HTML_LENGTH // len(sentinel) + 1)
        with self.assertRaises(CommentTooLongError) as raised:
            self.add_comment(content)
        message = str(raised.exception)
        self.assertNotIn(sentinel, message)
        self.assertIn(f"{MAX_COMMENT_HTML_LENGTH:,}", message)
        self.assertIn(f"{len(content):,}", message)

    def test_content_that_is_not_a_string_passes_through(self):
        extract = form_utils.extract_images_from_html
        self.assertIsNone(extract(self.todo, None, is_private=True))
        long_bytes = b"x" * (MAX_COMMENT_HTML_LENGTH + 1)
        self.assertIs(extract(self.todo, long_bytes, is_private=True), long_bytes)
