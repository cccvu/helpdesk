from unittest.mock import patch

import frappe
from frappe.model import rename_doc as frappe_rename_doc
from frappe.model.document import Document
from frappe.tests.utils import FrappeTestCase

from helpdesk.overrides import document
from helpdesk.overrides.document import ignore_client_validate_rename
from helpdesk.test_utils import (
    create_contact,
    get_team_rule_state,
    make_agent,
    make_team,
    make_ticket,
)


class TestValidatedRename(FrappeTestCase):
    """Every rename a client asks for is validated: the caller's
    validate_rename and force are ignored."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.addCleanup(setattr, Document, "rename", Document.rename)
        ignore_client_validate_rename()
        self.agent = make_agent("validated_rename_agent@example.com")
        self.team = make_team("Test Rename Shim", [self.agent], disabled=True).name

    def tearDown(self):
        frappe.set_user("Administrator")
        for team in frappe.get_all(
            "HD Team", filters={"name": ["like", "Test Rename Shim%"]}, pluck="name"
        ):
            frappe.delete_doc("HD Team", team, force=True, ignore_permissions=True)

    def test_installer_is_idempotent(self):
        installed = Document.rename
        ignore_client_validate_rename()
        self.assertIs(Document.rename, installed)

    def test_rename_is_still_whitelisted(self):
        doc = frappe.get_doc("HD Team", self.team)
        frappe.is_whitelisted(doc.rename.__func__)

    def test_reader_cannot_skip_rename_validation(self):
        state = get_team_rule_state(self.team)
        frappe.db.savepoint("validated_rename")
        frappe.set_user(self.agent)
        try:
            doc = frappe.get_doc("HD Team", self.team)
            self.assertTrue(doc.has_permission("read"))
            # As run_doc_method calls it for a client.
            with self.assertRaises(frappe.PermissionError):
                doc.run_method(
                    "rename", name="Test Rename Shim 2", validate_rename=False
                )
        finally:
            frappe.set_user("Administrator")
            frappe.db.rollback(save_point="validated_rename")

        self.assertTrue(frappe.db.exists("HD Team", self.team))
        self.assertFalse(frappe.db.exists("HD Team", "Test Rename Shim 2"))
        self.assertEqual(get_team_rule_state(self.team), state)

    def test_writer_cannot_force_a_rename(self):
        ticket = make_ticket(subject="Test Rename Shim Ticket").name
        new_name = "Test Rename Shim Forced"
        frappe.db.savepoint("forced_rename")
        frappe.set_user(self.agent)
        try:
            doc = frappe.get_doc("HD Ticket", ticket)
            self.assertTrue(doc.has_permission("write"))
            # As run_doc_method calls it for a client.
            with self.assertRaisesRegex(
                frappe.ValidationError, "not allowed to be renamed"
            ):
                doc.run_method("rename", name=new_name, force=True)
        finally:
            frappe.set_user("Administrator")
            frappe.db.rollback(save_point="forced_rename")

        self.assertTrue(frappe.db.exists("HD Ticket", ticket))
        self.assertFalse(frappe.db.exists("HD Ticket", new_name))

    def test_validated_rename_still_works(self):
        doc = frappe.get_doc("HD Team", self.team)
        doc.rename("Test Rename Shim Renamed")

        self.assertEqual(doc.name, "Test Rename Shim Renamed")
        self.assertTrue(frappe.db.exists("HD Team", "Test Rename Shim Renamed"))

    def test_validated_merge_still_works(self):
        target = make_team("Test Rename Shim Target", [self.agent], disabled=True)
        doc = frappe.get_doc("HD Team", self.team)
        doc.rename(target.name, merge=True)

        self.assertFalse(frappe.db.exists("HD Team", self.team))
        self.assertTrue(frappe.db.exists("HD Team", target.name))

    def test_update_document_title_still_renames(self):
        name = frappe_rename_doc.update_document_title(
            doctype="HD Team", docname=self.team, name="Test Rename Shim Title"
        )

        self.assertEqual(name, "Test Rename Shim Title")
        self.assertTrue(frappe.db.exists("HD Team", "Test Rename Shim Title"))


class TestRenameUsesStoredDocument(FrappeTestCase):
    """Document.rename checks and renames the stored document."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.addCleanup(setattr, Document, "rename", Document.rename)
        ignore_client_validate_rename()
        self.agent = make_agent("stored_rename_agent@example.com")

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()

    def make_board(self, name, **values):
        return frappe.get_doc(
            {
                "doctype": "Kanban Board",
                "kanban_board_name": name,
                "reference_doctype": "ToDo",
                "field_name": "status",
                "private": 0,
                **values,
            }
        ).insert()

    def assertCopyRenameRefused(self, stored, new_name):
        """As the agent, rename a copy of `stored` that names the agent as its
        owner, as a client may send it; the stored owner is Administrator."""
        frappe.set_user(self.agent)
        try:
            self.assertTrue(frappe.has_permission(stored.doctype, "read", stored.name))
            self.assertFalse(
                frappe.has_permission(stored.doctype, "write", stored.name)
            )
            copy = frappe.get_doc({**stored.as_dict(), "owner": self.agent})
            with self.assertRaises(frappe.PermissionError):
                copy.run_method("rename", name=new_name)
        finally:
            frappe.set_user("Administrator")

        self.assertTrue(frappe.db.exists(stored.doctype, stored.name))
        self.assertFalse(frappe.db.exists(stored.doctype, new_name))

    def test_kanban_board_copy_needs_stored_write(self):
        board = self.make_board("Test Stored Rename Board")
        self.assertEqual(board.owner, "Administrator")

        self.assertCopyRenameRefused(board, "Test Stored Rename Board Moved")

    def test_contact_copy_needs_stored_write(self):
        name = create_contact(
            "Test Stored Rename Contact",
            "stored_rename_contact@example.com",
            user=False,
        )["contact"]
        contact = frappe.get_doc("Contact", name)
        self.assertEqual(contact.owner, "Administrator")

        self.assertCopyRenameRefused(contact, "Test Stored Rename Contact Moved")

    def test_rename_uses_stored_document(self):
        board = self.make_board("Test Stored Rename Hooked", filters="[]")
        copy = frappe.get_doc(
            {**board.as_dict(), "filters": '[["ToDo", "status", "=", "Open"]]'}
        )
        copy.flags.from_caller = True
        seen = []

        def before_rename(doc, old, new, merge=False):
            seen.append((doc.filters, doc.flags.from_caller))

        with patch.object(type(board), "before_rename", before_rename, create=True):
            copy.rename("Test Stored Rename Hooked 2")

        self.assertEqual(seen, [("[]", True)])
        self.assertEqual(copy.name, "Test Stored Rename Hooked 2")
        self.assertEqual(copy.filters, "[]")
        self.assertFalse(frappe.db.exists("Kanban Board", board.name))

    def test_rename_is_not_callable_by_path(self):
        with self.assertRaises(AttributeError):
            frappe.get_attr("helpdesk.overrides.document.rename")
        with self.assertRaises(ImportError):
            frappe.get_attr("helpdesk.overrides.document._ClientRename.rename")
        self.assertIn(Document.rename, frappe.whitelisted)


class TestValidatedRenameDoc(FrappeTestCase):
    """The whitelisted frappe.rename_doc ignores a client's force and
    ignore_if_exists, through Frappe's whitelisted-method override hook."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.agent = make_agent("validated_rename_doc_agent@example.com")
        self.team = make_team("Test Rename Doc", [self.agent], disabled=True).name

    def tearDown(self):
        frappe.set_user("Administrator")
        for team in frappe.get_all(
            "HD Team", filters={"name": ["like", "Test Rename Doc%"]}, pluck="name"
        ):
            frappe.delete_doc("HD Team", team, force=True, ignore_permissions=True)

    def client_rename_doc(self):
        """frappe.rename_doc as Frappe resolves it for a client's request."""
        return frappe.get_attr(frappe.override_whitelisted_method("frappe.rename_doc"))

    def test_hook_points_at_the_override(self):
        self.assertEqual(
            frappe.get_hooks("override_whitelisted_methods")["frappe.rename_doc"],
            ["helpdesk.overrides.document.rename_doc"],
        )
        self.assertIs(self.client_rename_doc(), document.rename_doc)
        frappe.is_whitelisted(document.rename_doc)

    def test_writer_cannot_force_a_rename(self):
        ticket = make_ticket(subject="Test Rename Doc Ticket").name
        new_name = "Test Rename Doc Forced"
        frappe.db.savepoint("forced_rename_doc")
        frappe.set_user(self.agent)
        try:
            self.assertTrue(frappe.has_permission("HD Ticket", "write", ticket))
            with self.assertRaisesRegex(
                frappe.ValidationError, "not allowed to be renamed"
            ):
                self.client_rename_doc()(
                    doctype="HD Ticket",
                    old=ticket,
                    new=new_name,
                    force=True,
                    ignore_if_exists=True,
                )
        finally:
            frappe.set_user("Administrator")
            frappe.db.rollback(save_point="forced_rename_doc")

        self.assertTrue(frappe.db.exists("HD Ticket", ticket))
        self.assertFalse(frappe.db.exists("HD Ticket", new_name))

    def test_cannot_overwrite_an_existing_name(self):
        target = make_team("Test Rename Doc Target", [self.agent], disabled=True)
        with self.assertRaisesRegex(frappe.ValidationError, "select another name"):
            self.client_rename_doc()(
                doctype="HD Team",
                old=self.team,
                new=target.name,
                ignore_if_exists=True,
            )

        self.assertTrue(frappe.db.exists("HD Team", self.team))

    def test_validated_rename_still_works(self):
        name = self.client_rename_doc()(
            doctype="HD Team", old=self.team, new="Test Rename Doc Renamed"
        )

        self.assertEqual(name, "Test Rename Doc Renamed")
        self.assertFalse(frappe.db.exists("HD Team", self.team))
        self.assertTrue(frappe.db.exists("HD Team", "Test Rename Doc Renamed"))

    def test_validated_merge_still_works(self):
        target = make_team("Test Rename Doc Merged", [self.agent], disabled=True)
        self.client_rename_doc()(
            doctype="HD Team", old=self.team, new=target.name, merge=True
        )

        self.assertFalse(frappe.db.exists("HD Team", self.team))
        self.assertTrue(frappe.db.exists("HD Team", target.name))
