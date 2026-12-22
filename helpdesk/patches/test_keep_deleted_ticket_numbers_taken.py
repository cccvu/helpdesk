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

    def test_deleted_ticket_number_is_kept(self):
        number = self.current + 5
        deleted = frappe.get_doc(
            {
                "doctype": "Deleted Document",
                "deleted_doctype": "HD Ticket",
                "deleted_name": str(number),
                "data": "{}",
            }
        )
        deleted.db_insert()
        self.addCleanup(frappe.db.delete, "Deleted Document", deleted.name)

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
