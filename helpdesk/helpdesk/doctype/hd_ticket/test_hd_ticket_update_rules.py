# Copyright (c) 2026, Frappe Technologies and Contributors
# See license.txt

from contextlib import contextmanager

import frappe
from frappe.permissions import setup_custom_perms
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.ticket import assign_ticket_to_agent
from helpdesk.test_utils import (
    create_contact,
    create_user,
    insert_as,
    make_agent,
    make_ticket,
    set_value_as,
)

PORTAL_USER = "rules_portal_user@example.com"
OTHER_REQUESTER = "rules_other_requester@example.com"
INTEGRATION_USER = "rules_integration_user@example.com"
INTEGRATION_ROLE = "Rules Ticket Integration"
AGENT = "rules_agent@example.com"
AGENT2 = "rules_agent2@example.com"


@contextmanager
def owner_ticket_role(role: str, user: str):
    """Within the block, `user` is a System User (not an agent) whose `role`
    may read, create and write the HD Tickets it owns, as an integration's
    service user is set up to insert tickets for other requesters."""
    if not frappe.db.exists("Role", role):
        frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
            ignore_permissions=True
        )
    create_user(user).add_roles(role)
    created = setup_custom_perms("HD Ticket")
    row = frappe.get_doc(
        {
            "doctype": "Custom DocPerm",
            "parent": "HD Ticket",
            "parenttype": "DocType",
            "parentfield": "permissions",
            "role": role,
            "permlevel": 0,
            "if_owner": 1,
            "read": 1,
            "create": 1,
            "write": 1,
        }
    ).insert(ignore_permissions=True)
    frappe.clear_cache(doctype="HD Ticket")
    try:
        yield user
    finally:
        if created:
            frappe.db.delete("Custom DocPerm", {"parent": "HD Ticket"})
        else:
            frappe.db.delete("Custom DocPerm", {"name": row.name})
        frappe.clear_cache(doctype="HD Ticket")


def feedback_option() -> str:
    name = frappe.db.get_value("HD Ticket Feedback Option", {}, "name")
    if name:
        return name
    return (
        frappe.get_doc(
            {"doctype": "HD Ticket Feedback Option", "label": "Rules", "rating": 1}
        )
        .insert(ignore_permissions=True)
        .name
    )


def assigned(ticket) -> list[str]:
    return [a["name"] for a in ticket.get_assigned_agents() or []]


class TestHDTicketUpdateRules(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        create_contact("Rules Portal", PORTAL_USER)
        make_agent(AGENT)
        make_agent(AGENT2)

    def tearDown(self):
        frappe.set_user("Administrator")

    def portal_ticket(self, **values):
        return make_ticket(raised_by=PORTAL_USER, **values)

    def test_portal_user_is_a_website_user(self):
        self.assertEqual(
            frappe.db.get_value("User", PORTAL_USER, "user_type"), "Website User"
        )

    # raised_by on insert

    def test_portal_user_raises_tickets_only_as_themselves(self):
        ticket = insert_as(
            PORTAL_USER,
            {"doctype": "HD Ticket", "subject": "Mine", "raised_by": OTHER_REQUESTER},
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket["name"], "raised_by"), PORTAL_USER
        )

    def test_system_user_raises_tickets_for_another_requester(self):
        with owner_ticket_role(INTEGRATION_ROLE, INTEGRATION_USER) as user:
            self.assertEqual(
                frappe.db.get_value("User", user, "user_type"), "System User"
            )
            ticket = insert_as(
                user,
                {
                    "doctype": "HD Ticket",
                    "subject": "Form",
                    "raised_by": OTHER_REQUESTER,
                },
            )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket["name"], "raised_by"),
            OTHER_REQUESTER,
        )

    def test_agent_raises_tickets_for_another_requester(self):
        ticket = insert_as(
            AGENT,
            {"doctype": "HD Ticket", "subject": "Phone", "raised_by": OTHER_REQUESTER},
        )
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket["name"], "raised_by"),
            OTHER_REQUESTER,
        )

    # raised_by on update

    def test_non_agent_cannot_change_raised_by(self):
        ticket = self.portal_ticket()
        with self.assertRaises(frappe.PermissionError):
            set_value_as(
                PORTAL_USER, "HD Ticket", ticket.name, {"raised_by": OTHER_REQUESTER}
            )

    def test_system_user_cannot_change_raised_by_of_its_ticket(self):
        with owner_ticket_role(INTEGRATION_ROLE, INTEGRATION_USER) as user:
            ticket = insert_as(
                user,
                {
                    "doctype": "HD Ticket",
                    "subject": "Form",
                    "raised_by": OTHER_REQUESTER,
                },
            )
            with self.assertRaises(frappe.PermissionError):
                set_value_as(user, "HD Ticket", ticket["name"], {"raised_by": user})
            # Its other edits still save.
            set_value_as(user, "HD Ticket", ticket["name"], {"subject": "Edited"})

    def test_agent_changes_raised_by(self):
        ticket = self.portal_ticket()
        set_value_as(AGENT, "HD Ticket", ticket.name, {"raised_by": OTHER_REQUESTER})
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "raised_by"), OTHER_REQUESTER
        )

    def test_save_without_permission_checks_changes_raised_by(self):
        ticket = self.portal_ticket()
        frappe.set_user(PORTAL_USER)
        doc = frappe.get_doc("HD Ticket", ticket.name)
        doc.raised_by = OTHER_REQUESTER
        doc.save(ignore_permissions=True)
        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "raised_by"), OTHER_REQUESTER
        )

    # Closed or rated tickets

    def test_non_agent_cannot_edit_a_closed_ticket(self):
        # Raised by email, not through the portal: still locked once closed.
        ticket = self.portal_ticket(via_customer_portal=0)
        frappe.db.set_value("HD Ticket", ticket.name, "status", "Closed")
        with self.assertRaises(frappe.PermissionError):
            set_value_as(PORTAL_USER, "HD Ticket", ticket.name, {"subject": "Again"})

    def test_non_agent_cannot_edit_a_rated_ticket(self):
        ticket = self.portal_ticket(via_customer_portal=0)
        frappe.db.set_value("HD Ticket", ticket.name, "feedback", feedback_option())
        with self.assertRaises(frappe.PermissionError):
            set_value_as(PORTAL_USER, "HD Ticket", ticket.name, {"subject": "Again"})

    def test_system_user_cannot_edit_its_closed_ticket(self):
        with owner_ticket_role(INTEGRATION_ROLE, INTEGRATION_USER) as user:
            ticket = insert_as(
                user,
                {
                    "doctype": "HD Ticket",
                    "subject": "Form",
                    "raised_by": OTHER_REQUESTER,
                },
            )
            frappe.db.set_value("HD Ticket", ticket["name"], "status", "Closed")
            with self.assertRaises(frappe.PermissionError):
                set_value_as(user, "HD Ticket", ticket["name"], {"subject": "Again"})

    def test_agent_edits_a_closed_ticket(self):
        ticket = self.portal_ticket()
        frappe.db.set_value("HD Ticket", ticket.name, "status", "Closed")
        set_value_as(AGENT, "HD Ticket", ticket.name, {"subject": "Agent edit"})
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "subject"), "Agent edit"
        )

    def test_save_without_permission_checks_edits_a_closed_ticket(self):
        ticket = self.portal_ticket()
        frappe.db.set_value("HD Ticket", ticket.name, "status", "Closed")
        frappe.set_user(PORTAL_USER)
        doc = frappe.get_doc("HD Ticket", ticket.name)
        doc.subject = "Server edit"
        doc.save(ignore_permissions=True)
        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "subject"), "Server edit"
        )

    # via_customer_portal

    def test_non_agent_cannot_change_via_customer_portal(self):
        for start in (0, 1):
            ticket = self.portal_ticket(via_customer_portal=start)
            with self.assertRaises(frappe.PermissionError):
                set_value_as(
                    PORTAL_USER,
                    "HD Ticket",
                    ticket.name,
                    {"via_customer_portal": int(not start)},
                )

    def test_agent_changes_via_customer_portal(self):
        ticket = self.portal_ticket(via_customer_portal=0)
        set_value_as(AGENT, "HD Ticket", ticket.name, {"via_customer_portal": 1})
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "via_customer_portal"), 1
        )

    # assign_agent

    def test_non_agent_cannot_assign(self):
        ticket = self.portal_ticket()
        frappe.set_user(PORTAL_USER)
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc("HD Ticket", ticket.name).assign_agent(AGENT)
        frappe.set_user("Administrator")
        self.assertEqual(assigned(ticket), [])

    def test_assignee_must_be_an_agent(self):
        ticket = self.portal_ticket()
        frappe.set_user(AGENT)
        with self.assertRaises(frappe.ValidationError):
            frappe.get_doc("HD Ticket", ticket.name).assign_agent(PORTAL_USER)
        frappe.set_user("Administrator")
        self.assertEqual(assigned(ticket), [])

    def test_agent_assigns_an_agent(self):
        ticket = self.portal_ticket()
        frappe.set_user(AGENT)
        frappe.get_doc("HD Ticket", ticket.name).assign_agent(AGENT2)
        frappe.set_user("Administrator")
        self.assertIn(AGENT2, assigned(ticket))

    def test_agent_assigns_themselves(self):
        ticket = self.portal_ticket()
        frappe.set_user(AGENT)
        assign_ticket_to_agent(ticket.name)
        frappe.set_user("Administrator")
        self.assertIn(AGENT, assigned(ticket))
