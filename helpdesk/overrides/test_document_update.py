import json
from contextlib import contextmanager
from unittest.mock import patch

import frappe
import frappe.client
from frappe.model.document import Document
from frappe.tests.utils import FrappeTestCase

from helpdesk.overrides.document_update import refuse_identity_changes
from helpdesk.test_utils import (
    create_contact,
    insert_as,
    make_agent,
    make_ticket,
    set_value_as,
)

INSTALLER = "helpdesk.overrides.document_update.refuse_identity_changes"
AGENT = "identity_guard_agent@example.com"
OTHER_AGENT = "identity_guard_other_agent@example.com"
REQUESTER = "identity_guard_requester@example.com"
OTHER_REQUESTER = "identity_guard_other_requester@example.com"
PRIVATE = "Identity Guard Private Reply"
COPY = "Identity Guard Copied Reply"
REFUSED = "An update can't save a record as new or change its name or doctype."


class TestRefuseIdentityChanges(FrappeTestCase):
    """An update applied to a stored record can't save it as a new record or
    write it to another record, whoever asks."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.suite_update = Document.update
        self.addCleanup(setattr, Document, "update", Document.update)
        refuse_identity_changes()
        make_agent(AGENT)
        make_agent(OTHER_AGENT)
        for name in frappe.get_all(
            "HD Saved Reply", {"name": ["like", "Identity Guard%"]}, pluck="name"
        ):
            frappe.delete_doc("HD Saved Reply", name, force=True)
        self.reply = self.make_reply(OTHER_AGENT, PRIVATE)

    def tearDown(self):
        frappe.set_user("Administrator")

    def make_reply(self, owner: str, title: str) -> str:
        return insert_as(
            owner,
            {
                "doctype": "HD Saved Reply",
                "title": title,
                "message": "<p>Only for its owner</p>",
                "scope": "Personal",
            },
        )["name"]

    @contextmanager
    def rolled_back(self):
        """Each attempt starts from the same state, even when one succeeds."""
        frappe.db.savepoint("identity_guard")
        try:
            yield
        finally:
            frappe.db.rollback(save_point="identity_guard")

    def assert_reply_untouched(self, before: int):
        self.assertEqual(frappe.db.count("HD Saved Reply"), before)
        self.assertFalse(frappe.db.exists("HD Saved Reply", COPY))
        self.assertEqual(
            frappe.db.get_value("HD Saved Reply", self.reply, "owner"), OTHER_AGENT
        )

    def test_hooks_install_the_guard_for_requests_and_jobs(self):
        self.assertIn(INSTALLER, frappe.get_hooks("before_request"))
        self.assertIn(INSTALLER, frappe.get_hooks("before_job"))

    def test_before_tests_installs_the_guard_for_every_test(self):
        self.assertIn(
            "helpdesk.test_utils.before_tests", frappe.get_hooks("before_tests")
        )
        # Already in place before setUp installs it for this class
        self.assertTrue(getattr(self.suite_update, "_refuses_identity_changes", False))

    def test_installer_is_idempotent(self):
        installed = Document.update
        refuse_identity_changes()
        self.assertIs(Document.update, installed)

    def test_update_cannot_save_a_record_as_new(self):
        before = frappe.db.count("HD Saved Reply")
        for values in (
            {"__islocal": 1, "name": COPY, "title": COPY},
            {"__islocal": 1, "title": COPY},
            {"name": "", "title": COPY},
            {"name": None, "title": COPY},
        ):
            with self.subTest(values=values), self.rolled_back():
                with self.assertRaises(frappe.PermissionError):
                    set_value_as(AGENT, "HD Saved Reply", self.reply, values)
                self.assert_reply_untouched(before)

    def test_bulk_update_cannot_save_a_record_as_new(self):
        before = frappe.db.count("HD Saved Reply")
        doc = {
            "doctype": "HD Saved Reply",
            "docname": self.reply,
            "name": "",
            "title": COPY,
        }
        frappe.set_user(AGENT)
        try:
            failed = frappe.client.bulk_update(json.dumps([doc]))["failed_docs"]
        finally:
            frappe.set_user("Administrator")
        self.assertEqual(len(failed), 1)
        self.assertIn("PermissionError", failed[0]["exc"])
        self.assert_reply_untouched(before)

    def test_v2_update_cannot_change_a_records_identity(self):
        from frappe.api.v2 import update_doc

        before = frappe.db.count("HD Saved Reply")
        previous_form = frappe.local.form_dict
        self.addCleanup(setattr, frappe.local, "form_dict", previous_form)
        for values in (
            {"__islocal": 1, "title": COPY},
            {"name": "", "title": COPY},
            {"name": self.make_reply(AGENT, COPY + " 2"), "title": COPY},
        ):
            with self.subTest(values=values), self.rolled_back():
                frappe.set_user(AGENT)  # resets form_dict, so set it after
                frappe.local.form_dict = frappe._dict(values)
                try:
                    with self.assertRaisesRegex(frappe.PermissionError, REFUSED):
                        update_doc("HD Saved Reply", self.reply)
                finally:
                    frappe.set_user("Administrator")
                self.assertEqual(frappe.db.count("HD Saved Reply"), before + 1)
                self.assertFalse(frappe.db.exists("HD Saved Reply", COPY))
                self.assertEqual(
                    frappe.db.get_value("HD Saved Reply", self.reply, "title"), PRIVATE
                )

    def test_bulk_edit_cannot_save_a_record_as_new(self):
        from frappe.desk.doctype.bulk_update.bulk_update import (
            submit_cancel_or_update_docs,
        )

        before = frappe.db.count("HD Saved Reply")
        errors = []
        frappe.set_user(AGENT)
        try:
            # Bulk edit commits each record and rolls back a failed one; patched
            # out so the test's transaction stays intact.
            with (
                patch.object(frappe.db, "commit"),
                patch.object(frappe.db, "rollback"),
                patch.object(
                    frappe,
                    "log_error",
                    side_effect=lambda *args, **kwargs: errors.append(
                        frappe.get_traceback()
                    ),
                ),
            ):
                failed = submit_cancel_or_update_docs(
                    "HD Saved Reply",
                    json.dumps([self.reply]),
                    "update",
                    json.dumps({"__islocal": 1, "title": COPY}),
                )
        finally:
            frappe.set_user("Administrator")
        self.assertEqual(failed, [self.reply])
        self.assertEqual(len(errors), 1)
        self.assertIn(REFUSED, errors[0])
        self.assert_reply_untouched(before)

    def test_requester_cannot_copy_another_requesters_ticket(self):
        mine, theirs = self.make_requester_tickets()
        before = frappe.db.count("HD Ticket")
        with self.assertRaises(frappe.PermissionError):
            set_value_as(
                REQUESTER, "HD Ticket", theirs, {"__islocal": 1, "contact": ""}
            )
        self.assertEqual(frappe.db.count("HD Ticket"), before)
        self.assertFalse(
            frappe.db.exists("HD Ticket", {"subject": "Theirs", "owner": REQUESTER})
        )

    def test_update_cannot_write_a_record_to_another_record(self):
        todos = []
        for owner in (AGENT, OTHER_AGENT):
            frappe.set_user(owner)
            try:
                todos.append(
                    frappe.get_doc(
                        {"doctype": "ToDo", "description": f"Identity guard {owner}"}
                    ).insert()
                )
            finally:
                frappe.set_user("Administrator")
        mine, theirs = todos
        fields = ["description", "owner", "creation", "modified", "allocated_to"]
        stored = frappe.db.get_value("ToDo", theirs.name, fields, as_dict=True)
        # Even knowing every value the save compares with the stored record
        values = {
            "name": theirs.name,
            "owner": stored.owner,
            "creation": str(stored.creation),
            "modified": str(stored.modified),
            "allocated_to": AGENT,
        }
        with self.assertRaises(frappe.PermissionError):
            set_value_as(AGENT, "ToDo", mine.name, values)
        self.assertEqual(
            frappe.db.get_value("ToDo", theirs.name, fields, as_dict=True), stored
        )

    def test_update_cannot_change_the_doctype(self):
        doc = frappe.get_doc("HD Saved Reply", self.reply)
        with self.assertRaises(frappe.PermissionError):
            doc.update({"doctype": "HD Ticket"})

    def test_child_row_cannot_change_its_name(self):
        user = frappe.get_doc("User", AGENT)
        row = user.roles[0]
        with self.assertRaises(frappe.PermissionError):
            row.update({"name": "another-row"})

    def test_same_name_and_doctype_still_update(self):
        mine = self.make_reply(AGENT, COPY)
        set_value_as(
            AGENT,
            "HD Saved Reply",
            mine,
            {
                "name": mine.upper(),
                "doctype": "HD Saved Reply",
                "message": "<p>Edited</p>",
            },
        )
        self.assertEqual(
            frappe.db.get_value("HD Saved Reply", mine, "message"), "<p>Edited</p>"
        )
        ticket = make_ticket(subject="Identity guard numeric name")
        set_value_as(
            "Administrator",
            "HD Ticket",
            ticket.name,
            {"name": str(ticket.name), "subject": "Renamed subject"},
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "subject"),
            "Renamed subject",
        )

    def test_plain_field_update_still_works(self):
        mine = self.make_reply(AGENT, COPY)
        set_value_as(AGENT, "HD Saved Reply", mine, {"message": "<p>Plain</p>"})
        self.assertEqual(
            frappe.db.get_value("HD Saved Reply", mine, "message"), "<p>Plain</p>"
        )

    def test_new_documents_and_loads_are_untouched(self):
        new = frappe.new_doc("HD Saved Reply")
        new.update(
            {
                "doctype": "HD Saved Reply",
                "name": COPY,
                "__islocal": 1,
                "title": COPY,
                "message": "<p>New</p>",
                "scope": "Personal",
            }
        )
        new.insert()
        self.assertTrue(frappe.db.exists("HD Saved Reply", COPY))

        loaded = frappe.get_doc("HD Saved Reply", self.reply)
        loaded.reload()
        self.assertEqual(loaded.name, self.reply)

        user = frappe.get_doc("User", AGENT)
        user.reload()
        self.assertTrue(user.roles)
        user.append("roles", {"role": "Agent Manager"})
        self.assertEqual(user.roles[-1].role, "Agent Manager")

        copy = frappe.copy_doc(loaded)
        copy.title = COPY + " 2"
        copy.insert()
        self.assertTrue(frappe.db.exists("HD Saved Reply", COPY + " 2"))

        from_dict = frappe.get_doc(loaded.as_dict())
        self.assertEqual(from_dict.name, self.reply)

    def make_requester_tickets(self) -> tuple[str, str]:
        tickets = []
        for name, email, subject in (
            ("Identity Guard Mine", REQUESTER, "Mine"),
            ("Identity Guard Theirs", OTHER_REQUESTER, "Theirs"),
        ):
            create_contact(name, email)
            frappe.set_user(email)
            try:
                tickets.append(make_ticket(subject=subject).name)
            finally:
                frappe.set_user("Administrator")
        return tickets[0], tickets[1]
