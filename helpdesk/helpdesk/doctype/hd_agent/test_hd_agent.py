# Copyright (c) 2022, Frappe Technologies and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.client import insert as client_insert
from frappe.client import rename_doc as client_rename_doc
from frappe.client import set_value as client_set_value
from frappe.share import add as share_add
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.agent import sent_invites
from helpdesk.api.auth import get_user
from helpdesk.helpdesk.doctype.hd_agent.hd_agent import update_agent_role
from helpdesk.setup.setup_wizard import setup_complete
from helpdesk.test_utils import (
    create_user,
    delete_agent_user,
    make_agent,
    make_agent_manager,
    make_team,
    make_ticket,
    set_agent_availability,
    set_agent_status_enabled,
    share_doc_as,
    user_roles,
)


class TestHDAgent(FrappeTestCase):
    test_user = "test_user@test.com"

    def setUp(self):
        # Frappe only resets the session user per class, so tests that switch user
        # leak into every later one. Reset both ends, as the rest of the suite does.
        frappe.set_user("Administrator")
        make_agent(self.test_user, first_name="Test User")
        # Rollback is per-class, so availability leaks between tests. Reset to a
        # known status or "did this change?" assertions depend on test order.
        set_agent_availability(self.test_user, "Active")

    def tearDown(self):
        frappe.set_user("Administrator")

    def _disable_status(self, status: str):
        set_agent_status_enabled(status, 0)
        self.addCleanup(set_agent_status_enabled, status, 1)

    def _set_availability_as(self, user: str, agent: str, availability: str):
        """Submit the payload agentStatus.ts sends, as `user`."""
        frappe.set_user(user)
        return client_set_value(
            doctype="HD Agent",
            name=agent,
            fieldname="availability",
            value=availability,
        )

    def test_agent_renaming_themselves_updates_agent_name(self):
        # Start from a known name: other tests in this module commit.
        frappe.db.set_value(
            "User", self.test_user, {"first_name": "Test", "last_name": "User"}
        )
        frappe.db.set_value("HD Agent", self.test_user, "agent_name", "Test User")
        frappe.set_user(self.test_user)
        client_set_value(
            "User", self.test_user, {"first_name": "Jane", "last_name": "Doe"}
        )
        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("HD Agent", self.test_user, "agent_name"), "Jane Doe"
        )

    def test_agent_cannot_rename_another_agent(self):
        other = make_agent("rename_other@test.com", first_name="Other Agent")
        frappe.set_user(self.test_user)
        with self.assertRaises(frappe.PermissionError):
            client_set_value("User", other, "first_name", "Renamed")

    def test_agent_name_change_still_renames_user(self):
        client_set_value("HD Agent", self.test_user, "agent_name", "Mary Ann Smith")
        user = frappe.db.get_value(
            "User", self.test_user, ["first_name", "last_name"], as_dict=True
        )
        self.assertEqual((user.first_name, user.last_name), ("Mary", "Ann Smith"))
        self.assertEqual(
            frappe.db.get_value("HD Agent", self.test_user, "agent_name"),
            "Mary Ann Smith",
        )

    def _reset_name(self):
        # Start from a known name: other tests in this module commit.
        frappe.db.set_value(
            "User",
            self.test_user,
            {"first_name": "Test", "middle_name": "", "last_name": "User"},
        )
        frappe.db.set_value("HD Agent", self.test_user, "agent_name", "Test User")

    def test_agent_name_change_clears_middle_name(self):
        self._reset_name()
        frappe.db.set_value("User", self.test_user, "middle_name", "Quincy")
        client_set_value("HD Agent", self.test_user, "agent_name", "Jane Doe")
        user = frappe.db.get_value(
            "User", self.test_user, ["middle_name", "full_name"], as_dict=True
        )
        self.assertFalse(user.middle_name)
        self.assertEqual(user.full_name, "Jane Doe")
        self.assertEqual(
            frappe.db.get_value("HD Agent", self.test_user, "agent_name"), "Jane Doe"
        )

    def test_stale_agent_form_cannot_save_over_a_user_rename(self):
        self._reset_name()
        stale = frappe.get_doc("HD Agent", self.test_user)
        client_set_value(
            "User", self.test_user, {"first_name": "Jane", "last_name": "Doe"}
        )
        with self.assertRaises(frappe.TimestampMismatchError):
            stale.save()
        self.assertEqual(
            frappe.db.get_value("HD Agent", self.test_user, "agent_name"), "Jane Doe"
        )

    # a new agent defaults to the Active-category status (looked up, not hardcoded)
    def test_new_agent_defaults_to_active_status(self):
        agent = make_agent("defaults_active@test.com", first_name="Defaults Active")

        self.assertEqual(
            frappe.db.get_value("HD Agent", agent, "availability"), "Active"
        )

    def test_unauthorized_role_update(self):
        frappe.set_user(self.test_user)

        frappe.flags.in_test = False

        try:
            with self.assertRaises(frappe.PermissionError):
                update_agent_role(self.test_user, "System Manager")
        finally:
            frappe.flags.in_test = True

    # the frontend now writes this straight through frappe.client.set_value, so a
    # plain agent must be able to save their own record without elevated rights
    def test_agent_can_set_own_availability(self):
        frappe.set_user(self.test_user)

        agent = frappe.get_doc("HD Agent", self.test_user)
        agent.availability = "Away"
        agent.save()

        stored = frappe.db.get_value(
            "HD Agent",
            {"user": self.test_user},
            ["availability", "availability_changed_on"],
            as_dict=True,
        )
        self.assertEqual(stored.availability, "Away")
        self.assertIsNotNone(stored.availability_changed_on)

    # the exact payload desk/src/stores/agentStatus.ts now submits
    def test_client_set_value_updates_availability(self):
        self._set_availability_as(self.test_user, self.test_user, "Away")

        self.assertEqual(
            frappe.db.get_value("HD Agent", self.test_user, "availability"), "Away"
        )

    # HD Agent grants the Agent role blanket write, so without the has_permission
    # hook any agent could flip a colleague's status through client.set_value
    def test_agent_cannot_set_another_agents_availability(self):
        other = make_agent("other_agent@test.com", first_name="Other Agent")

        with self.assertRaises(frappe.PermissionError):
            self._set_availability_as(self.test_user, other, "Away")

        self.assertEqual(
            frappe.db.get_value("HD Agent", other, "availability"), "Active"
        )

    # managers still administer everyone — the Agents settings page depends on it
    def test_manager_can_set_another_agents_availability(self):
        other = make_agent("managed_agent@test.com", first_name="Managed Agent")
        manager = make_agent("agent_manager@test.com", first_name="Agent Manager")
        frappe.get_doc("User", manager).add_roles("Agent Manager")

        self._set_availability_as(manager, other, "Away")

        self.assertEqual(frappe.db.get_value("HD Agent", other, "availability"), "Away")

    # reads stay open — presence dots and assignment pickers list every agent
    def test_agent_can_still_read_another_agent(self):
        other = make_agent("readable_agent@test.com", first_name="Readable Agent")
        frappe.set_user(self.test_user)

        self.assertTrue(frappe.has_permission("HD Agent", "read", doc=other))
        self.assertFalse(frappe.has_permission("HD Agent", "write", doc=other))

    def test_agent_cannot_share_another_agents_record(self):
        other = make_agent("shared_agent@test.com", first_name="Shared Agent")
        set_agent_availability(other, "Active")

        for rights in ({"write": 1}, {}):
            with self.subTest(rights=rights), self.assertRaises(frappe.PermissionError):
                share_doc_as(
                    self.test_user, "HD Agent", other, self.test_user, **rights
                )

        self.assertFalse(
            frappe.db.exists(
                "DocShare",
                {
                    "share_doctype": "HD Agent",
                    "share_name": other,
                    "user": self.test_user,
                },
            )
        )
        with self.assertRaises(frappe.PermissionError):
            self._set_availability_as(self.test_user, other, "Away")
        self.assertEqual(
            frappe.db.get_value("HD Agent", other, "availability"), "Active"
        )

    def test_share_permission_is_own_record_or_manager(self):
        other = make_agent("share_check_agent@test.com", first_name="Share Check")
        manager = make_agent_manager("share_check_manager@test.com")

        frappe.set_user(self.test_user)
        self.assertFalse(frappe.has_permission("HD Agent", "share", doc=other))
        self.assertTrue(frappe.has_permission("HD Agent", "share", doc=self.test_user))
        self.assertTrue(frappe.has_permission("HD Agent", "read", doc=other))

        frappe.set_user(manager)
        self.assertTrue(frappe.has_permission("HD Agent", "share", doc=other))

    def test_manager_can_share_an_agents_record(self):
        other = make_agent("manager_shared_agent@test.com", first_name="Shared")
        manager = make_agent_manager("sharing_manager@test.com")

        share = share_doc_as(manager, "HD Agent", other, self.test_user, write=1)
        self.addCleanup(frappe.delete_doc, "DocShare", share.name, force=True)

        self.assertTrue(share.write)
        self._set_availability_as(self.test_user, other, "Away")
        self.assertEqual(frappe.db.get_value("HD Agent", other, "availability"), "Away")

    # an availability that is not a configured HD Agent Status is rejected
    def test_availability_rejects_unknown_status(self):
        with self.assertRaises(frappe.ValidationError):
            set_agent_availability(self.test_user, "Not A Status")

    # a status that exists but is disabled is rejected too — the Link field alone
    # does not filter on `enable`, so the controller has to
    def test_availability_rejects_disabled_status(self):
        self._disable_status("Unavailable")

        with self.assertRaises(frappe.ValidationError):
            set_agent_availability(self.test_user, "Unavailable")

    # an agent already on a since-disabled status can still save other fields
    def test_disabled_status_does_not_block_unrelated_save(self):
        agent = set_agent_availability(self.test_user, "Unavailable")
        self._disable_status("Unavailable")

        agent.reload()
        agent.is_active = 0
        agent.save(ignore_permissions=True)

        self.assertEqual(
            frappe.db.get_value("HD Agent", agent.name, "availability"), "Unavailable"
        )

    # every write path broadcasts, so the desk form and the portal stay in sync
    def test_availability_change_is_published(self):
        with patch(
            "helpdesk.helpdesk.doctype.hd_agent.hd_agent.publish_event"
        ) as publish:
            agent = set_agent_availability(self.test_user, "Away")

        publish.assert_called_once()
        event, kwargs = publish.call_args[0][0], publish.call_args[1]
        self.assertEqual(event, "agent_availability_updated")
        self.assertEqual(kwargs["data"]["agent"], agent.name)
        self.assertEqual(kwargs["data"]["availability"], "Away")

    def test_save_without_availability_change_is_not_published(self):
        set_agent_availability(self.test_user, "Away")
        agent = frappe.get_doc("HD Agent", {"user": self.test_user})

        with patch(
            "helpdesk.helpdesk.doctype.hd_agent.hd_agent.publish_event"
        ) as publish:
            agent.is_active = 0
            agent.save(ignore_permissions=True)

        publish.assert_not_called()

    # the session payload (auth.get_user) carries the agent's current status, so
    # the frontend seeds availability without a dedicated round-trip
    def test_get_user_includes_availability(self):
        set_agent_availability(self.test_user, "Away")
        frappe.set_user(self.test_user)

        result = get_user()

        self.assertEqual(result["availability"], "Away")
        self.assertIsNotNone(result["availability_changed_on"])

    def _make_assignment_rule(self, team_name: str, members: list[str], rule: str):
        team = make_team(team_name, members)
        assignment_rule = frappe.get_doc("Assignment Rule", team.assignment_rule)
        if assignment_rule.rule != rule:
            assignment_rule.rule = rule
            assignment_rule.save(ignore_permissions=True)
            team.reload()
            team.save(ignore_permissions=True)
            assignment_rule.reload()
        assignment_rule.last_user = None
        return assignment_rule

    # Round Robin: away user is skipped, next user in list is picked
    def test_round_robin_skips_away_agent(self):
        active_user = make_agent("rr_active@test.com", first_name="RR Active")
        away_user = make_agent("rr_away@test.com", first_name="RR Away")
        set_agent_availability(active_user, "Active")
        set_agent_availability(away_user, "Away")

        assignment_rule = self._make_assignment_rule(
            "Test AR Round Robin", [away_user, active_user], "Round Robin"
        )

        picked = assignment_rule.get_user(make_ticket(subject="RR skip away"))

        self.assertEqual(picked, active_user)

    # Away agent is preferred over an Unavailable one if no Active is available
    def test_round_robin_prefers_away_over_unavailable(self):
        away_user = make_agent("rr_away_over_unavail@test.com", first_name="RR Away")
        unavailable_user = make_agent(
            "rr_unavailable@test.com", first_name="RR Unavailable"
        )
        set_agent_availability(away_user, "Away")
        set_agent_availability(unavailable_user, "Unavailable")

        assignment_rule = self._make_assignment_rule(
            "Test AR Away Over Unavailable",
            [unavailable_user, away_user],
            "Round Robin",
        )

        picked = assignment_rule.get_user(
            make_ticket(subject="RR away over unavailable")
        )

        self.assertEqual(picked, away_user)

    # A custom status under the Away category is tiered as away, not active
    def test_round_robin_uses_category_not_status_name(self):
        if not frappe.db.exists("HD Agent Status", "Lunch"):
            frappe.get_doc(
                {
                    "doctype": "HD Agent Status",
                    "agent_status": "Lunch",
                    "category": "Away",
                    "enable": 1,
                    "status_order": 5,
                }
            ).insert()

        active_user = make_agent("cat_active@test.com", first_name="Cat Active")
        lunch_user = make_agent("cat_lunch@test.com", first_name="Cat Lunch")
        set_agent_availability(active_user, "Active")
        set_agent_availability(lunch_user, "Lunch")

        assignment_rule = self._make_assignment_rule(
            "Test AR Category Away", [lunch_user, active_user], "Round Robin"
        )

        picked = assignment_rule.get_user(make_ticket(subject="RR category away"))

        self.assertEqual(picked, active_user)

    # Load Balancing: away user is excluded from the candidate pool
    def test_load_balancing_skips_away_agent(self):
        active_user = make_agent("lb_active@test.com", first_name="LB Active")
        away_user = make_agent("lb_away@test.com", first_name="LB Away")
        set_agent_availability(active_user, "Active")
        set_agent_availability(away_user, "Away")

        assignment_rule = self._make_assignment_rule(
            "Test AR Load Balancing", [away_user, active_user], "Load Balancing"
        )

        picked = assignment_rule.get_user(make_ticket(subject="LB skip away"))

        self.assertEqual(picked, active_user)

    # Weighted Distribution: away user is removed from the weighted pool
    def test_weighted_distribution_skips_away_agent(self):
        active_user = make_agent("wd_active@test.com", first_name="WD Active")
        away_user = make_agent("wd_away@test.com", first_name="WD Away")
        set_agent_availability(active_user, "Active")
        set_agent_availability(away_user, "Away")

        assignment_rule = self._make_assignment_rule(
            "Test AR Weighted", [away_user, active_user], "Weighted Distribution"
        )

        picked_users = {
            assignment_rule.get_user(make_ticket(subject=f"WD skip away {i}"))
            for i in range(5)
        }

        self.assertEqual(picked_users, {active_user})

    def test_assignment_rule_falls_back_when_all_agents_are_away(self):
        """If every member is Away, still assign rather than leave the ticket orphaned."""
        first_user = make_agent("ar_all_away_1@test.com", first_name="All Away 1")
        second_user = make_agent("ar_all_away_2@test.com", first_name="All Away 2")
        set_agent_availability(first_user, "Away")
        set_agent_availability(second_user, "Away")

        team = make_team("Test AR All Away", [first_user, second_user])
        assignment_rule = frappe.get_doc("Assignment Rule", team.assignment_rule)
        assignment_rule.last_user = None

        picked = assignment_rule.get_user(make_ticket(subject="AR all away"))

        self.assertIn(picked, {first_user, second_user})

    # Based on field: test to check if assignment rule ignores away status and assigns as per document field value
    def test_based_on_field_ignores_away_filter(self):
        away_user = make_agent("bf_away@test.com", first_name="BF Away")
        set_agent_availability(away_user, "Away")

        assignment_rule = self._make_assignment_rule(
            "Test AR Based on Field", [away_user], "Round Robin"
        )
        assignment_rule.rule = "Based on Field"
        assignment_rule.field = "raised_by"
        assignment_rule.save(ignore_permissions=True)

        ticket = make_ticket(subject="BF ignore away", raised_by=away_user)

        self.assertEqual(assignment_rule.get_user(ticket), away_user)

    # Manual assignment: backend must allow assigning an Away agent
    def test_manual_assignment_allows_away_agent(self):
        away_user = make_agent("manual_away@test.com", first_name="Manual Away")
        set_agent_availability(away_user, "Away")

        ticket = make_ticket(subject="Manual to away agent")
        ticket.assign_agent(away_user)

        assignees = frappe.get_all(
            "ToDo",
            filters={
                "reference_type": "HD Ticket",
                "reference_name": ticket.name,
                "status": "Open",
            },
            pluck="allocated_to",
        )
        self.assertIn(away_user, assignees)

    def tearDown(self):
        frappe.set_user("Administrator")
        # Delete the teams created here so their auto-created assignment rules (and
        # the cached Assignment Rule doctype-map) don't leak into other tests and
        # break ticket creation with a phantom "... - Support Rotation not found".
        for team in frappe.get_all(
            "HD Team", filters={"name": ["like", "Test AR%"]}, pluck="name"
        ):
            frappe.delete_doc("HD Team", team, force=True, ignore_permissions=True)


class TestHDAgentCreation(FrappeTestCase):
    """Only agent managers make someone else an agent.

    An HD Agent row makes its user an agent (is_agent() looks it up by name),
    and inserting one grants the Agent role, so every route to a row named
    after another user must be closed to plain agents.
    """

    def setUp(self):
        frappe.set_user("Administrator")
        # One agent per test: a route that works would move the row away.
        self.agent = make_agent(
            f"{self._testMethodName}@agent.test", first_name="Plain Agent"
        )

    def tearDown(self):
        frappe.set_user("Administrator")

    def assertNotAgent(self, user: str):
        self.assertFalse(frappe.db.exists("HD Agent", user))
        self.assertFalse(frappe.db.exists("HD Agent", {"user": user}))
        self.assertNotIn("Agent", user_roles(user))

    def assertAgent(self, user: str):
        self.assertEqual(frappe.db.get_value("HD Agent", user, "user"), user)
        self.assertIn("Agent", user_roles(user))

    def _use_fresh_users(self, *users: str):
        """Remove users (and their agents) now and after the test, so a rename
        onto them doesn't depend on what earlier runs left behind."""
        for user in users:
            delete_agent_user(user)
            self.addCleanup(delete_agent_user, user)

    def _insert_agent_as(self, actor: str, user: str):
        frappe.set_user(actor)
        try:
            return client_insert(
                {"doctype": "HD Agent", "user": user, "agent_name": "New Agent"}
            )
        finally:
            frappe.set_user("Administrator")

    def test_agent_cannot_create_agent_for_another_user(self):
        victim = create_user("creation_victim_insert@test.com").name

        with self.assertRaises(frappe.PermissionError):
            self._insert_agent_as(self.agent, victim)

        self.assertNotAgent(victim)

    def test_agent_cannot_invite_agents(self):
        victim = create_user("creation_victim_invite@test.com").name
        frappe.set_user(self.agent)

        with self.assertRaises(frappe.PermissionError):
            sent_invites([victim], send_welcome_mail_to_user=False)

        frappe.set_user("Administrator")
        self.assertNotAgent(victim)

    def test_agent_manager_can_create_agent_for_another_user(self):
        manager = make_agent_manager("creation_manager@test.com")
        user = create_user("creation_by_manager@test.com").name

        self._insert_agent_as(manager, user)

        self.assertAgent(user)

    def test_agent_manager_can_still_invite_existing_users(self):
        manager = make_agent_manager("creation_inviting_manager@test.com")
        user = create_user("creation_invited_by_manager@test.com").name
        frappe.set_user(manager)

        sent_invites([user], send_welcome_mail_to_user=False)

        frappe.set_user("Administrator")
        self.assertAgent(user)

    def test_system_manager_can_create_agent_for_another_user(self):
        admin = create_user("creation_system_manager@test.com")
        admin.add_roles("System Manager")
        user = create_user("creation_by_system_manager@test.com").name

        self._insert_agent_as(admin.name, user)

        self.assertAgent(user)

    # an agent whose row is missing (the role was granted by hand) may add it
    def test_agent_can_create_their_own_missing_record(self):
        user = create_user("creation_self@test.com")
        user.add_roles("Agent")

        self._insert_agent_as(user.name, user.name)

        self.assertAgent(user.name)

    def test_agent_cannot_move_their_record_to_another_user(self):
        victim = create_user("creation_victim_move@test.com").name
        frappe.set_user(self.agent)

        # a refused permission check carries its message in the flags, not the error
        frappe.flags.error_message = None
        with self.assertRaises(frappe.PermissionError):
            client_set_value("HD Agent", self.agent, "user", victim)
        self.assertIn("'write' permission on", frappe.flags.error_message)

        frappe.set_user("Administrator")
        self.assertNotAgent(victim)
        self.assertEqual(
            frappe.db.get_value("HD Agent", self.agent, "user"), self.agent
        )

    # sharing their own row with write access overrides the per-record check,
    # so the user must be fixed by the controller, not only by permissions
    def test_sharing_does_not_let_an_agent_move_their_record(self):
        victim = create_user("creation_victim_share@test.com").name
        frappe.set_user(self.agent)
        share_add("HD Agent", self.agent, self.agent, write=1)

        with self.assertRaisesRegex(frappe.ValidationError, "user can't be changed"):
            client_set_value("HD Agent", self.agent, "user", victim)

        frappe.set_user("Administrator")
        self.assertNotAgent(victim)
        self.assertEqual(
            frappe.db.get_value("HD Agent", self.agent, "user"), self.agent
        )

    # managers can't move a row either: it would leave its old user half an agent
    def test_manager_cannot_move_an_agent_to_another_user(self):
        user = create_user("creation_move_by_manager@test.com").name
        agent = frappe.get_doc("HD Agent", self.agent)
        agent.user = user

        with self.assertRaisesRegex(frappe.ValidationError, "user can't be changed"):
            agent.save()

        self.assertNotAgent(user)

    def test_agent_cannot_rename_their_record_to_another_user(self):
        victim = create_user("creation_victim_rename@test.com").name
        frappe.set_user(self.agent)

        with self.assertRaisesRegex(
            frappe.ValidationError, "can only be renamed to its user"
        ):
            client_rename_doc("HD Agent", self.agent, victim)

        frappe.set_user("Administrator")
        self.assertNotAgent(victim)
        self.assertTrue(frappe.db.exists("HD Agent", self.agent))

    # a row left under a user's old email can still be renamed to match
    def test_record_can_be_renamed_to_its_user(self):
        old = "creation_old_email@test.com"
        new = "creation_new_email@test.com"
        self._use_fresh_users(old, new)
        make_agent(old, first_name="Renamed")
        frappe.rename_doc("User", old, new)
        # leave the row under the old email
        frappe.db.sql("update `tabHD Agent` set name=%s where name=%s", (old, new))
        self.assertEqual(frappe.db.get_value("HD Agent", old, "user"), new)

        frappe.rename_doc("HD Agent", old, new)

        self.assertAgent(new)
        self.assertFalse(frappe.db.exists("HD Agent", old))

    def test_renaming_a_user_renames_their_agent(self):
        old = "creation_rename_old@test.com"
        new = "creation_rename_new@test.com"
        self._use_fresh_users(old, new)
        make_agent(old, first_name="Renamed User")

        frappe.rename_doc("User", old, new)

        self.assertFalse(frappe.db.exists("HD Agent", old))
        self.assertEqual(frappe.get_all("HD Agent", {"user": new}, pluck="name"), [new])
        self.assertAgent(new)
        agent = frappe.get_doc("HD Agent", new)
        agent.is_active = 0
        agent.save()
        self.assertEqual(frappe.db.get_value("HD Agent", new, "is_active"), 0)

    # merging a user into their other account keeps the target agent and moves
    # the old agent's records onto it
    def test_merging_a_user_merges_their_agent(self):
        old = "creation_merge_old@test.com"
        new = "creation_merge_new@test.com"
        team_name = "Test Agent Merge Team"
        self._use_fresh_users(old, new)
        make_agent(old, first_name="Merge Old")
        make_agent(new, first_name="Merge New")
        frappe.db.set_value("HD Agent", new, "is_active", 0)
        team = make_team(team_name, [old])
        self.addCleanup(
            frappe.delete_doc, "HD Team", team.name, force=True, ignore_permissions=True
        )
        comment = frappe.get_doc("HD Agent", old).add_comment("Comment", "kept")

        frappe.rename_doc("User", old, new, merge=True)

        self.assertFalse(frappe.db.exists("HD Agent", old))
        self.assertEqual(frappe.get_all("HD Agent", {"user": new}, pluck="name"), [new])
        target = frappe.db.get_value(
            "HD Agent", new, ["agent_name", "is_active"], as_dict=True
        )
        self.assertEqual((target.agent_name, target.is_active), ("Merge New", 0))
        self.assertEqual(
            frappe.db.get_value("Comment", comment.name, "reference_name"), new
        )
        team.reload()
        self.assertEqual([row.user for row in team.users], [new])
        self.assertAgent(new)

    # a row named after the new email but owned by someone else is stale; merging
    # into it would hand the renamed user's records to that other account
    def test_rename_onto_another_users_agent_is_refused(self):
        old = "creation_stale_old@test.com"
        new = "creation_stale_new@test.com"
        other = "creation_stale_other@test.com"
        self._use_fresh_users(old, new, other)
        make_agent(old, first_name="Stale Old")
        make_agent(new, first_name="Stale New")
        create_user(other)
        frappe.db.set_value("HD Agent", new, "user", other)

        # a request rolls back everything when the rename is refused
        frappe.db.savepoint("user_rename")
        with self.assertRaisesRegex(frappe.ValidationError, "belongs to another user"):
            frappe.rename_doc("User", old, new, merge=True)
        frappe.db.rollback(save_point="user_rename")

        self.assertTrue(frappe.db.exists("User", old))
        self.assertEqual(frappe.db.get_value("HD Agent", old, "user"), old)
        self.assertEqual(frappe.db.get_value("HD Agent", new, "user"), other)
        self.assertAgent(old)

    def test_renaming_a_user_without_an_agent_makes_none(self):
        old = "creation_plain_old@test.com"
        new = "creation_plain_new@test.com"
        self._use_fresh_users(old, new)
        create_user(old)

        frappe.rename_doc("User", old, new)

        self.assertTrue(frappe.db.exists("User", new))
        self.assertNotAgent(new)

    # a row named after the old email but owned by someone else isn't the
    # renamed user's agent, so it neither moves nor blocks the rename
    def test_renaming_a_user_leaves_another_users_stale_row(self):
        old = "creation_leave_old@test.com"
        new = "creation_leave_new@test.com"
        other = "creation_leave_other@test.com"
        self._use_fresh_users(old, new, other)
        make_agent(old, first_name="Leave Old")
        create_user(other)
        frappe.db.set_value("HD Agent", old, "user", other)

        frappe.rename_doc("User", old, new)

        self.assertTrue(frappe.db.exists("User", new))
        self.assertEqual(frappe.db.get_value("HD Agent", old, "user"), other)
        self.assertFalse(frappe.db.exists("HD Agent", new))

    def test_merging_an_agent_into_a_plain_user_keeps_them_an_agent(self):
        old = "creation_merge_plain_old@test.com"
        new = "creation_merge_plain_new@test.com"
        self._use_fresh_users(old, new)
        make_agent(old, first_name="Merge Plain")
        create_user(new)

        frappe.rename_doc("User", old, new, merge=True)

        self.assertFalse(frappe.db.exists("HD Agent", old))
        self.assertEqual(frappe.get_all("HD Agent", {"user": new}, pluck="name"), [new])
        self.assertAgent(new)

    # names compare case-insensitively, so the agent's own row must not be
    # taken for a merge target
    def test_a_case_only_user_rename_renames_the_agent(self):
        old = "creation_case@test.com"
        new = "Creation_Case@test.com"
        self._use_fresh_users(old)
        make_agent(old, first_name="Case Only")

        frappe.rename_doc("User", old, new)

        self.assertEqual(frappe.get_all("HD Agent", {"user": new}, pluck="name"), [new])
        self.assertAgent(new)

    def test_accepted_agent_invitation_creates_agent(self):
        email = "creation_invitee@test.com"
        invitation = frappe.get_doc(
            {
                "doctype": "User Invitation",
                "email": email,
                "app_name": "helpdesk",
                "redirect_to_path": "/helpdesk",
                "roles": [{"role": "Agent"}],
            }
        ).insert()

        # frappe.core.api.user_invitation.accept_invitation, as a guest
        frappe.set_user("Guest")
        invitation.accept(ignore_permissions=True)
        frappe.set_user("Administrator")

        self.assertAgent(email)

    def test_setup_wizard_creates_first_agent(self):
        user = create_user("creation_setup@test.com").name

        setup_complete({"email": user})

        self.assertAgent(user)
