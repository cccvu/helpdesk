# Copyright (c) 2022, Frappe Technologies and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.contact import delete_contact
from helpdesk.test_utils import (
    create_contact,
    create_customer,
    custom_docperm,
    make_agent,
    make_ticket,
)


class TestDeleteContact(FrappeTestCase):
    def setUp(self) -> None:
        frappe.set_user("Administrator")

    def tearDown(self) -> None:
        frappe.set_user("Administrator")

    def test_delete_contact_unlinks_tickets_and_invitations(self) -> None:
        email = "delete-contact-unlink@example.com"
        contact, customer, ticket, invitation = self.setup_contact_for_delete(
            "Test Contact Unlink", email
        )

        delete_contact(contact["contact"])

        self.assertFalse(frappe.db.exists("Contact", contact["contact"]))
        ticket.reload()
        self.assertIsNone(ticket.contact)
        invitation.reload()
        self.assertIsNone(invitation.contact)
        self.assertFalse(
            frappe.db.exists(
                "HD Customer Member",
                {"parent": customer.name, "contact_name": contact["contact"]},
            )
        )

    def test_delete_contact_deletes_linked_tickets(self) -> None:
        email = "delete-contact-tickets@example.com"
        contact, _, ticket, invitation = self.setup_contact_for_delete(
            "Test Contact Delete Tickets", email
        )

        delete_contact(contact["contact"], delete_tickets=True)

        self.assertFalse(frappe.db.exists("Contact", contact["contact"]))
        self.assertFalse(frappe.db.exists("HD Ticket", ticket.name))
        invitation.reload()
        self.assertIsNone(invitation.contact)

    def test_delete_contact_clears_customer_primary_contact(self) -> None:
        email = "delete-contact-primary@example.com"
        contact_doc, customer, _, _ = self.setup_contact_for_delete(
            "Test Contact Primary", email
        )
        customer.primary_contact = contact_doc["contact"]
        customer.save()

        delete_contact(contact_doc["contact"])

        customer.reload()
        self.assertIsNone(customer.primary_contact)

    def test_only_managers_delete_a_contacts_tickets(self) -> None:
        # an agent who may delete contacts
        user = make_agent("delete-contact-agent@example.com")

        with custom_docperm("Contact", "Agent", delete=1):
            contact, _, ticket, _ = self.setup_contact_for_delete(
                "Test Contact Agent Delete", "delete-contact-agent-c@example.com"
            )
            frappe.set_user(user)
            try:
                with self.assertRaisesRegex(
                    frappe.PermissionError, "Only managers can delete tickets"
                ):
                    delete_contact(contact["contact"], delete_tickets=True)
            finally:
                frappe.set_user("Administrator")

        self.assertTrue(frappe.db.exists("Contact", contact["contact"]))
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "contact"),
            contact["contact"],
        )

    def test_delete_contact_deletes_its_merged_tickets(self) -> None:
        contact, _, newer, _ = self.setup_contact_for_delete(
            "Test Contact Merged", "delete-contact-merged@example.com"
        )
        older = make_ticket(customer=newer.customer, contact=contact["contact"])
        frappe.db.set_value("HD Ticket", older.name, "merged_with", newer.name)
        frappe.db.set_value("HD Ticket", newer.name, "ticket_split_from", older.name)

        delete_contact(contact["contact"], delete_tickets=True)

        self.assertFalse(frappe.db.exists("Contact", contact["contact"]))
        self.assertFalse(frappe.db.exists("HD Ticket", older.name))
        self.assertFalse(frappe.db.exists("HD Ticket", newer.name))

    def test_delete_contact_changes_nothing_when_a_ticket_stays(self) -> None:
        contact, customer, ticket, invitation = self.setup_contact_for_delete(
            "Test Contact Atomic", "delete-contact-atomic@example.com"
        )
        other = make_ticket(customer=customer.name, contact=contact["contact"])
        # a ticket outside the contact's links to one of its tickets
        outside = make_ticket()
        frappe.db.set_value("HD Ticket", outside.name, "merged_with", ticket.name)

        frappe.db.savepoint("delete_contact")
        with patch.object(frappe.db, "commit") as commit:
            with self.assertRaises(frappe.LinkExistsError):
                delete_contact(contact["contact"], delete_tickets=True)
        # what the request handler does with the failed request
        frappe.db.rollback(save_point="delete_contact")

        commit.assert_not_called()
        self.assertTrue(frappe.db.exists("Contact", contact["contact"]))
        for name in (ticket.name, other.name):
            self.assertEqual(
                frappe.db.get_value("HD Ticket", name, "contact"), contact["contact"]
            )
        self.assertTrue(
            frappe.db.exists(
                "HD Customer Member",
                {"parent": customer.name, "contact_name": contact["contact"]},
            )
        )
        self.assertEqual(
            frappe.db.get_value("User Invitation", invitation.name, "contact"),
            contact["contact"],
        )

    def setup_contact_for_delete(self, customer_name: str, email: str):
        for inv in frappe.db.get_all("User Invitation", {"email": email}, pluck="name"):
            frappe.delete_doc("User Invitation", inv, force=True)

        contact = create_contact("DeleteContact", email, user=False)
        customer = create_customer(
            customer_name, [{"contact_name": contact["contact"]}]
        )
        ticket = make_ticket(customer=customer.name, contact=contact["contact"])
        invitation = frappe.get_doc(
            {
                "doctype": "User Invitation",
                "email": email,
                "app_name": "helpdesk",
                "redirect_to_path": "/helpdesk",
                "roles": [{"role": "HD Customer"}],
                "customer": customer.name,
                "contact": contact["contact"],
            }
        ).insert(ignore_permissions=True)
        return contact, customer, ticket, invitation
