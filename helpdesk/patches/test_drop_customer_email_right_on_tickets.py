import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.patches import drop_customer_email_right_on_tickets as patch
from helpdesk.test_utils import create_contact, custom_docperm, make_ticket

CUSTOMER = "email_right_customer@example.com"
ROLES = ("HD Customer", "HD Customer Manager")


class TestDropCustomerEmailRightOnTickets(FrappeTestCase):
    def test_customers_have_no_email_right_on_tickets(self):
        rows = frappe.get_all(
            "DocPerm",
            filters={"parent": "HD Ticket", "role": ["in", ROLES]},
            fields=["role", "email"],
        )
        self.assertEqual({r.role for r in rows}, set(ROLES))
        self.assertFalse(any(r.email for r in rows))

    def test_patch_drops_the_right_from_custom_docperms(self):
        create_contact("Email Right", CUSTOMER)
        ticket = make_ticket(raised_by=CUSTOMER).name
        with custom_docperm("HD Ticket", "HD Customer", email=1):
            self.assertTrue(
                frappe.has_permission("HD Ticket", "email", doc=ticket, user=CUSTOMER)
            )
            patch.execute()
            self.assertFalse(
                frappe.has_permission("HD Ticket", "email", doc=ticket, user=CUSTOMER)
            )
