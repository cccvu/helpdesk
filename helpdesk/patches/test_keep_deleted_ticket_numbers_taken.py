import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.patches import keep_deleted_ticket_numbers_taken as patch
from helpdesk.test_utils import (
    add_ticket_todo_and_comment,
    get_ticket_series_current,
    make_ticket,
    set_ticket_series_current,
)


class TestKeepDeletedTicketNumbersTaken(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        self.addCleanup(set_ticket_series_current, get_ticket_series_current())
        # Start past every number the site already holds.
        patch.execute()
        self.current = get_ticket_series_current()

    def add_deleted_ticket(self, name: str):
        deleted = frappe.get_doc(
            {
                "doctype": "Deleted Document",
                "deleted_doctype": "HD Ticket",
                "deleted_name": name,
                "data": "{}",
            }
        )
        deleted.db_insert()
        self.addCleanup(frappe.db.delete, "Deleted Document", deleted.name)

    def test_deleted_ticket_number_is_kept(self):
        number = self.current + 5
        self.add_deleted_ticket(str(number))

        patch.execute()

        self.assertEqual(get_ticket_series_current(), number)
        self.assertGreater(int(make_ticket().name), number)

    def test_referenced_ticket_number_is_kept(self):
        number = self.current + 7
        todo, comment = add_ticket_todo_and_comment(str(number))
        self.addCleanup(frappe.db.delete, "ToDo", todo)
        self.addCleanup(frappe.db.delete, "Comment", comment)

        patch.execute()

        self.assertEqual(get_ticket_series_current(), number)
        self.assertGreater(int(make_ticket().name), number)

    def test_other_names_and_doctypes_are_ignored(self):
        for name in (f"{self.current + 9}-a", f"x{self.current + 9}", "9" * 19):
            todo, comment = add_ticket_todo_and_comment(name)
            self.addCleanup(frappe.db.delete, "ToDo", todo)
            self.addCleanup(frappe.db.delete, "Comment", comment)
        other = frappe.get_doc(
            {
                "doctype": "ToDo",
                "description": "Other doctype",
                "reference_type": "HD Team",
                "reference_name": str(self.current + 9),
            }
        )
        other.db_insert()
        self.addCleanup(frappe.db.delete, "ToDo", other.name)

        patch.execute()
        patch.execute()

        self.assertEqual(get_ticket_series_current(), self.current)

    def test_numbers_the_series_cannot_hold_are_ignored(self):
        """The series counter is a signed 32-bit int."""
        for name in ("2147483648", "9999999999", "9" * 18):
            self.add_deleted_ticket(name)

        patch.execute()

        self.assertEqual(get_ticket_series_current(), self.current)

    def test_largest_number_the_series_holds_is_kept(self):
        for name in ("2147483647", "2147483648"):
            self.add_deleted_ticket(name)

        patch.execute()

        self.assertEqual(get_ticket_series_current(), 2147483647)

    def test_every_ticket_reference_exists(self):
        """The patch skips a missing table or column, so a renamed one would
        otherwise go unnoticed."""
        for doctype, doctype_field, name_field in patch.TICKET_REFERENCES:
            with self.subTest(doctype=doctype, name_field=name_field):
                self.assertTrue(frappe.db.table_exists(doctype), doctype)
                for field in (doctype_field, name_field):
                    if field:
                        self.assertTrue(frappe.db.has_column(doctype, field), field)
