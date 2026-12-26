import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk import ticket_reader
from helpdesk.helpdesk.doctype.hd_ticket import hd_ticket
from helpdesk.overrides import file


class TestTicketReaderEntryPoints(FrappeTestCase):
    """Each entry point of the ticket reader rule calls helpdesk.ticket_reader."""

    def test_hooks_call_the_reader_module(self):
        doc_events = frappe.get_hooks("doc_events")
        has_permission = frappe.get_hooks("has_permission")
        expected = [
            (
                doc_events.get("ToDo", {}).get("validate"),
                "refuse_ticket_reader_activity",
            ),
            (
                doc_events.get("ToDo", {}).get("on_trash"),
                "refuse_ticket_reader_activity",
            ),
            (
                doc_events.get("Comment", {}).get("validate"),
                "refuse_ticket_reader_activity",
            ),
            (
                doc_events.get("Comment", {}).get("on_trash"),
                "refuse_ticket_reader_activity",
            ),
            (has_permission.get("File"), "ticket_reader_file_permission"),
        ]
        for paths, name in expected:
            with self.subTest(paths=paths, name=name):
                resolved = [
                    frappe.get_attr(path)
                    for path in paths or []
                    if path.startswith("helpdesk.")
                ]
                self.assertIn(getattr(ticket_reader, name), resolved)

    def test_ticket_and_file_use_the_reader_module(self):
        self.assertIs(hd_ticket.is_ticket_reader, ticket_reader.is_ticket_reader)
        self.assertIs(
            hd_ticket.refuse_ticket_readers, ticket_reader.refuse_ticket_readers
        )
        self.assertIs(hd_ticket.READER_PTYPES, ticket_reader.READER_PTYPES)
        self.assertIs(file.refuse_ticket_readers, ticket_reader.refuse_ticket_readers)
        self.assertIs(
            file.ticket_reader_file_permission,
            ticket_reader.ticket_reader_file_permission,
        )
