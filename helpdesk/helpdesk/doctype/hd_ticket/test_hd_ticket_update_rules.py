# Copyright (c) 2026, Frappe Technologies and Contributors
# See license.txt

from contextlib import contextmanager

import frappe
from frappe.permissions import setup_custom_perms
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.ticket import assign_ticket_to_agent
from helpdesk.test_utils import (
    assign_as,
    create_contact,
    create_user,
    deactivated_agent,
    insert_as,
    make_agent,
    make_ticket,
    set_value_as,
    unassign_as,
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


def open_assignees(ticket: str) -> list[str]:
    return frappe.get_all(
        "ToDo",
        filters={
            "reference_type": "HD Ticket",
            "reference_name": ticket,
            "status": "Open",
        },
        pluck="allocated_to",
    )


@contextmanager
def only_rule_assigning(agent: str):
    """Within the block, one enabled Assignment Rule assigns every new HD
    Ticket to `agent`, and the other ticket rules are off."""
    from frappe.cache_manager import clear_doctype_map

    enabled = frappe.get_all(
        "Assignment Rule",
        filters={"document_type": "HD Ticket", "disabled": 0},
        pluck="name",
    )
    for name in enabled:
        frappe.db.set_value("Assignment Rule", name, "disabled", 1)
    rule = frappe.get_doc(
        {
            "doctype": "Assignment Rule",
            "name": "Rules Auto Assign",
            "document_type": "HD Ticket",
            "assign_condition": "1",
            "rule": "Round Robin",
            "priority": 0,
            "description": "Automatic Assignment",
            "users": [{"user": agent}],
            "assignment_days": [
                {"day": day}
                for day in (
                    "Monday",
                    "Tuesday",
                    "Wednesday",
                    "Thursday",
                    "Friday",
                    "Saturday",
                    "Sunday",
                )
            ],
        }
    ).insert(ignore_permissions=True)
    clear_doctype_map("Assignment Rule", "HD Ticket")
    try:
        yield rule
    finally:
        frappe.delete_doc("Assignment Rule", rule.name, force=True)
        for name in enabled:
            frappe.db.set_value("Assignment Rule", name, "disabled", 0)
        clear_doctype_map("Assignment Rule", "HD Ticket")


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

    def test_assign_agent_refuses_an_inactive_agent(self):
        ticket = self.portal_ticket()
        with deactivated_agent(AGENT2):
            frappe.set_user(AGENT)
            with self.assertRaises(frappe.ValidationError):
                frappe.get_doc("HD Ticket", ticket.name).assign_agent(AGENT2)
        frappe.set_user("Administrator")
        self.assertEqual(open_assignees(ticket.name), [])

    # assign_to (the desk's assign dialog and REST clients)

    def test_assign_to_refuses_a_portal_user_as_assignee(self):
        ticket = self.portal_ticket()
        with self.assertRaises(frappe.ValidationError):
            assign_as(AGENT, "HD Ticket", ticket.name, [PORTAL_USER])
        self.assertEqual(open_assignees(ticket.name), [])
        self.assertFalse(
            frappe.db.exists(
                "DocShare",
                {"share_doctype": "HD Ticket", "share_name": ticket.name},
            )
        )

    def test_assign_to_refuses_an_inactive_agent(self):
        ticket = self.portal_ticket()
        with deactivated_agent(AGENT2):
            with self.assertRaises(frappe.ValidationError):
                assign_as(AGENT, "HD Ticket", ticket.name, [AGENT2])
        self.assertEqual(open_assignees(ticket.name), [])

    def test_assign_to_refuses_a_non_agent_who_reads_the_ticket(self):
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
                assign_as(user, "HD Ticket", ticket["name"], [AGENT])
        self.assertEqual(open_assignees(ticket["name"]), [])

    def test_portal_user_cannot_assign_their_ticket(self):
        ticket = self.portal_ticket()
        with self.assertRaises(frappe.PermissionError):
            assign_as(PORTAL_USER, "HD Ticket", ticket.name, [AGENT])
        with self.assertRaises(frappe.PermissionError):
            insert_as(
                PORTAL_USER,
                {
                    "doctype": "ToDo",
                    "description": "Mine",
                    "reference_type": "HD Ticket",
                    "reference_name": ticket.name,
                    "allocated_to": PORTAL_USER,
                },
            )
        self.assertEqual(open_assignees(ticket.name), [])

    def test_assignment_cannot_be_moved_to_a_non_agent(self):
        ticket = self.portal_ticket()
        assign_as(AGENT, "HD Ticket", ticket.name, [AGENT])
        todo = frappe.get_value(
            "ToDo",
            {"reference_name": ticket.name, "allocated_to": AGENT, "status": "Open"},
        )
        with self.assertRaises(frappe.ValidationError):
            set_value_as(AGENT, "ToDo", todo, {"allocated_to": PORTAL_USER})
        self.assertEqual(open_assignees(ticket.name), [AGENT])

    def test_assign_to_assigns_an_active_agent(self):
        ticket = self.portal_ticket()
        assign_as(AGENT, "HD Ticket", ticket.name, [AGENT2])
        self.assertEqual(open_assignees(ticket.name), [AGENT2])

    def test_administrator_assigns_through_assign_to(self):
        ticket = self.portal_ticket()
        assign_as("Administrator", "HD Ticket", ticket.name, ["Administrator"])
        self.assertEqual(open_assignees(ticket.name), ["Administrator"])

    def test_agent_unassigns_a_deactivated_agent(self):
        ticket = self.portal_ticket()
        assign_as(AGENT, "HD Ticket", ticket.name, [AGENT2])
        with deactivated_agent(AGENT2):
            unassign_as(AGENT, "HD Ticket", ticket.name, AGENT2)
        self.assertEqual(open_assignees(ticket.name), [])

    def test_assignment_rule_assigns_a_ticket_a_non_agent_inserts(self):
        with only_rule_assigning(AGENT) as rule:
            with owner_ticket_role(INTEGRATION_ROLE, INTEGRATION_USER) as user:
                ticket = insert_as(
                    user,
                    {
                        "doctype": "HD Ticket",
                        "subject": "Form",
                        "raised_by": OTHER_REQUESTER,
                    },
                )
            self.assertEqual(
                frappe.get_all(
                    "ToDo",
                    filters={
                        "reference_type": "HD Ticket",
                        "reference_name": ticket["name"],
                        "status": "Open",
                    },
                    fields=["allocated_to", "assignment_rule"],
                ),
                [{"allocated_to": AGENT, "assignment_rule": rule.name}],
            )

    # owner (Frappe refuses any change of it on save)

    def test_owner_cannot_be_changed(self):
        ticket = self.portal_ticket()
        owner = frappe.db.get_value("HD Ticket", ticket.name, "owner")
        for user in (PORTAL_USER, AGENT):
            with self.assertRaises(frappe.CannotChangeConstantError):
                set_value_as(user, "HD Ticket", ticket.name, {"owner": user})
        self.assertEqual(frappe.db.get_value("HD Ticket", ticket.name, "owner"), owner)
