# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

import json

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.helpdesk.doctype.hd_settings.helpers import (
    TEMPLATE_CONTEXTS,
    default_banner_msg,
    get_default_email_content,
    get_rendered_banner_msg,
)
from helpdesk.test_utils import (
    get_guest_ticket_permissions,
    make_agent,
    make_agent_manager,
    make_ticket,
    save_hd_settings_as,
    user_roles,
)

BANNER_FAILED = "Outside working hours banner could not be rendered"

DEFAULT_TEMPLATES = {
    "feedback_email_content": get_default_email_content("share_feedback"),
    "acknowledgement_email_content": get_default_email_content("acknowledgement"),
    "reply_email_to_agent_content": get_default_email_content("reply_to_agents"),
    "reply_via_agent_email_content": get_default_email_content("reply_via_agent"),
    "reply_to_template": "{% if doc.key %}support+{{ doc.name }}@example.com{% endif %}",
    "outside_working_hours_message": default_banner_msg,
}

BROKEN_TEMPLATES = (
    "{{ 1/0 }}",
    "<p>{{ doc.name </p>",
    "{{ frappe.session.user }}",
    '{{ frappe.db.get_value("User", "Administrator", "email") }}',
    "{{ 'x' * 10**11 }}",
)


def restore_settings(test, fields):
    previous = frappe.db.get_value(
        "HD Settings", "HD Settings", list(fields), as_dict=True
    )
    test.addCleanup(frappe.db.set_single_value, "HD Settings", previous)


def new_error_logs(before: set[str], method: str) -> list[str]:
    return [
        name
        for name in frappe.get_all(
            "Error Log", filters={"method": method}, pluck="name"
        )
        if name not in before
    ]


class TestHDSettings(FrappeTestCase):
    """
    Every HD Settings save syncs HD Ticket's Guest permission rule
    (before_save), so anyone who may save HD Settings must get through it.
    """

    def setUp(self):
        frappe.set_user("Administrator")
        self.manager = make_agent_manager(f"{self._testMethodName}@manager.test")
        frappe.get_doc("User", self.manager).add_roles("Agent")
        self.assertNotIn("System Manager", user_roles(self.manager))

    def tearDown(self):
        frappe.flags.in_test = True
        frappe.set_user("Administrator")
        settings = frappe.get_doc("HD Settings")
        settings.allow_anyone_to_create_tickets = 0
        settings.save()

    def test_agent_manager_can_save(self):
        save_hd_settings_as(
            self.manager, allow_anyone_to_create_tickets=0, brand_name="Desk"
        )

        self.assertEqual(
            frappe.db.get_single_value("HD Settings", "brand_name"), "Desk"
        )

    def test_brand_name_is_stored_as_plain_text(self):
        self.addCleanup(frappe.db.set_single_value, "HD Settings", "brand_name", "")

        save_hd_settings_as(self.manager, brand_name="Acme <b>Desk</b> <img src=x>")

        self.assertEqual(
            frappe.db.get_single_value("HD Settings", "brand_name"), "Acme Desk"
        )

    def test_agent_manager_turns_guest_tickets_off(self):
        save_hd_settings_as("Administrator", allow_anyone_to_create_tickets=1)
        guest_rules = get_guest_ticket_permissions()
        self.assertTrue(guest_rules)

        save_hd_settings_as(self.manager, allow_anyone_to_create_tickets=0)

        self.assertEqual(get_guest_ticket_permissions(), [])
        deleted = frappe.get_all(
            "Deleted Document",
            filters={
                "deleted_doctype": "Custom DocPerm",
                "deleted_name": ["in", guest_rules],
                "owner": self.manager,
            },
            pluck="data",
        )
        self.assertEqual(len(deleted), len(guest_rules))
        for data in deleted:
            rule = json.loads(data)
            self.assertEqual((rule["parent"], rule["role"]), ("HD Ticket", "Guest"))

    def test_agent_manager_cannot_turn_guest_tickets_on(self):
        save_hd_settings_as("Administrator", allow_anyone_to_create_tickets=0)

        with self.assertRaises(frappe.PermissionError):
            save_hd_settings_as(self.manager, allow_anyone_to_create_tickets=1)

        self.assertEqual(get_guest_ticket_permissions(), [])

    def test_agent_cannot_save(self):
        agent = make_agent(f"{self._testMethodName}@agent.test")

        with self.assertRaises(frappe.PermissionError):
            save_hd_settings_as(agent, allow_anyone_to_create_tickets=0)

    def test_save_copies_standard_ticket_permissions(self):
        frappe.db.delete("Custom DocPerm", {"parent": "HD Ticket"})

        save_hd_settings_as(self.manager, allow_anyone_to_create_tickets=0)

        standard, custom = (
            {
                (p.role, p.permlevel, p.if_owner)
                for p in frappe.get_all(
                    doctype,
                    filters={"parent": "HD Ticket"},
                    fields=["role", "permlevel", "if_owner"],
                )
            }
            for doctype in ("DocPerm", "Custom DocPerm")
        )
        self.assertTrue(standard)
        self.assertEqual(custom, standard)

    def test_guest_create_permission_follows_the_setting(self):
        for allowed in (0, 1, 0):
            with self.subTest(allow_anyone_to_create_tickets=allowed):
                save_hd_settings_as(
                    "Administrator", allow_anyone_to_create_tickets=allowed
                )
                self.assertEqual(
                    frappe.has_permission("HD Ticket", "create", user="Guest"),
                    bool(allowed),
                )

    def test_turning_guest_tickets_off_removes_only_the_guest_owner_rule(self):
        save_hd_settings_as("Administrator", allow_anyone_to_create_tickets=1)
        # Each differs from the removed rule (Guest, level 0, owner only) in one
        # key. The level-1 rule needs a level-0 Guest rule to stay valid.
        kept = {
            ("HD Customer", 0, 1),
            ("Guest", 0, 0),
            ("Guest", 1, 1),
        }
        names = [
            frappe.get_doc(
                {
                    "doctype": "Custom DocPerm",
                    "parent": "HD Ticket",
                    "parenttype": "DocType",
                    "parentfield": "permissions",
                    "role": role,
                    "permlevel": permlevel,
                    "if_owner": if_owner,
                    "read": 1,
                }
            )
            .insert(ignore_permissions=True)
            .name
            for role, permlevel, if_owner in sorted(kept)
        ]
        self.addCleanup(frappe.clear_cache, doctype="HD Ticket")
        self.addCleanup(frappe.db.delete, "Custom DocPerm", {"name": ["in", names]})

        save_hd_settings_as(self.manager, allow_anyone_to_create_tickets=0)

        rules = {
            (p.role, p.permlevel, p.if_owner)
            for p in frappe.get_all(
                "Custom DocPerm",
                filters={"parent": "HD Ticket"},
                fields=["role", "permlevel", "if_owner"],
            )
        }
        self.assertLessEqual(kept, rules)
        self.assertNotIn(("Guest", 0, 1), rules)


class TestHDSettingsTemplates(FrappeTestCase):
    """A template that would fall back to its default when used is refused at
    save, and a broken banner is logged at most once an hour."""

    def setUp(self):
        frappe.set_user("Administrator")
        restore_settings(self, TEMPLATE_CONTEXTS)

    def tearDown(self):
        frappe.set_user("Administrator")

    def test_every_template_field_is_checked(self):
        self.assertEqual(set(TEMPLATE_CONTEXTS), set(DEFAULT_TEMPLATES))

    def test_broken_templates_are_refused(self):
        manager = make_agent_manager("templates_manager@manager.test")
        for fieldname in TEMPLATE_CONTEXTS:
            for template in BROKEN_TEMPLATES:
                with self.subTest(field=fieldname, template=template):
                    with self.assertRaises(frappe.ValidationError):
                        save_hd_settings_as(manager, **{fieldname: template})
                    self.assertNotEqual(
                        frappe.db.get_single_value("HD Settings", fieldname), template
                    )

    def test_default_custom_and_empty_templates_save(self):
        custom = {
            "feedback_email_content": "<p>Rate #{{ doc.name }}: {{ url }}</p>",
            "acknowledgement_email_content": "<p>{{ doc.subject }} {{ unknown }}</p>",
            "reply_email_to_agent_content": "{{ message }} {{ ticket_url }}",
            "reply_via_agent_email_content": "<p>#{{ doc.name }}</p>{{ message }}",
            "reply_to_template": "support+{{ doc.name }}@example.com",
            "outside_working_hours_message": "Back {{ next_working_day }}",
        }
        save_hd_settings_as("Administrator", **DEFAULT_TEMPLATES)
        for fieldname in DEFAULT_TEMPLATES:
            # stored as Frappe sanitizes the HTML, so only check it is there
            self.assertTrue(frappe.db.get_single_value("HD Settings", fieldname))
        for values in (custom, dict.fromkeys(custom, "")):
            save_hd_settings_as("Administrator", **values)
            for fieldname, template in values.items():
                self.assertEqual(
                    frappe.db.get_single_value("HD Settings", fieldname) or "",
                    template,
                )

    def test_an_unchanged_stored_template_does_not_block_a_save(self):
        """A template stored before this check (or by a script) is only
        checked when it changes."""
        frappe.db.set_single_value(
            "HD Settings", "acknowledgement_email_content", "{{ 1/0 }}"
        )
        restore_settings(self, ["brand_name"])
        save_hd_settings_as("Administrator", brand_name="Desk")
        self.assertEqual(
            frappe.db.get_single_value("HD Settings", "brand_name"), "Desk"
        )

    def test_the_refusal_says_which_template_and_why(self):
        with self.assertRaises(frappe.ValidationError) as refused:
            save_hd_settings_as(
                "Administrator", outside_working_hours_message="{{ 1/0 }}"
            )
        message = str(refused.exception)
        self.assertIn(
            frappe.get_meta("HD Settings").get_label("outside_working_hours_message"),
            message,
        )
        self.assertIn("ZeroDivisionError", message)

    def test_a_custom_banner_renders(self):
        ticket = make_ticket()
        ticket.db_set("response_by", "2026-10-12 09:30:00")
        frappe.db.set_single_value(
            "HD Settings",
            "outside_working_hours_message",
            "Ticket {{ ticket.name }}: back by {{ next_working_day }}.",
        )
        self.assertEqual(
            get_rendered_banner_msg(ticket.name)["banner_msg"],
            f"Ticket {ticket.name}: back by Monday, 12 Oct.",
        )

    def test_a_broken_banner_is_logged_once_an_hour(self):
        ticket = make_ticket()
        # unique, so an earlier run's cached key doesn't hide this run's log
        broken = f"{{{{ 1/0 }}}}{frappe.generate_hash()}"
        frappe.db.set_single_value("HD Settings", "outside_working_hours_message", "")
        default = get_rendered_banner_msg(ticket.name)["banner_msg"]
        frappe.db.set_single_value(
            "HD Settings", "outside_working_hours_message", broken
        )
        before = set(frappe.get_all("Error Log", pluck="name"))
        for _ in range(3):
            self.assertEqual(
                get_rendered_banner_msg(ticket.name)["banner_msg"], default
            )
        self.assertEqual(len(new_error_logs(before, BANNER_FAILED)), 1)
