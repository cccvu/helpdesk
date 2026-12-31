# Copyright (c) 2022, Frappe Technologies and Contributors
# See license.txt

import frappe
from frappe.client import get as client_get
from frappe.tests.utils import FrappeTestCase

from helpdesk.helpdesk.doctype.hd_saved_reply.hd_saved_reply import has_permission
from helpdesk.test_utils import (
    delete_doc_as,
    insert_as,
    make_team,
    rename_doc_as,
    set_value_as,
)

# Test user emails
AGENT1 = "saved_reply_agent1@test.com"
AGENT2 = "saved_reply_agent2@test.com"
ADMIN_AGENT = "saved_reply_admin@test.com"

# Test team names
TEAM_A = "Test Team A"
TEAM_B = "Test Team B"


def make_user(email, first_name, roles=None):
    """Create a test user."""
    if frappe.db.exists("User", email):
        return frappe.get_doc("User", email)

    user = frappe.get_doc(
        {
            "doctype": "User",
            "email": email,
            "first_name": first_name,
            "send_welcome_email": 0,
        }
    )
    user.insert(ignore_permissions=True)

    if roles:
        for role in roles:
            user.add_roles(role)

    return user


def make_agent(user_email):
    """Create an HD Agent for the given user."""
    if frappe.db.exists("HD Agent", {"user": user_email}):
        return frappe.get_doc("HD Agent", {"user": user_email})
    name = user_email.split("@")[0] or "Agent"
    agent = frappe.get_doc(
        {"doctype": "HD Agent", "user": user_email, "agent_name": name}
    )
    agent.insert(ignore_permissions=True)
    return agent


def make_saved_reply(title, message, scope="Global", teams=None, owner=ADMIN_AGENT):
    """Create an HD Saved Reply."""
    doc = frappe.get_doc(
        {
            "doctype": "HD Saved Reply",
            "title": title,
            "message": message,
            "scope": scope,
            "teams": [{"team": t} for t in (teams or [])],
        }
    )
    doc.insert(ignore_permissions=True)

    frappe.db.set_value("HD Saved Reply", doc.name, "owner", owner)
    doc.reload()
    return doc


def set_hd_settings(
    restrict_tickets_by_agent_group=None, disable_saved_replies_global_scope=None
):
    """Update HD Settings."""
    if restrict_tickets_by_agent_group is not None:
        frappe.db.set_single_value(
            "HD Settings",
            "restrict_tickets_by_agent_group",
            restrict_tickets_by_agent_group,
        )
    if disable_saved_replies_global_scope is not None:
        frappe.db.set_single_value(
            "HD Settings",
            "disable_saved_replies_global_scope",
            disable_saved_replies_global_scope,
        )


class TestHDSavedReply(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        # Create test users
        make_user(AGENT1, "Agent One", ["Agent"])
        make_user(AGENT2, "Agent Two", ["Agent"])
        make_user(
            ADMIN_AGENT, "Admin Agent", ["Agent", "Agent Manager", "System Manager"]
        )

        # Create HD Agents
        make_agent(AGENT1)
        make_agent(AGENT2)
        make_agent(ADMIN_AGENT)

        # Create teams
        make_team(TEAM_A, [AGENT1])
        make_team(TEAM_B, [AGENT2])

    def setUp(self):
        # Clean up saved replies before each test
        frappe.db.delete("HD Saved Reply")
        # Reset settings to default
        set_hd_settings(
            restrict_tickets_by_agent_group=0, disable_saved_replies_global_scope=0
        )

    # ==========================================================================
    # SCOPE VISIBILITY TESTS
    # ==========================================================================

    def test_global_scope_visible_to_all_agents(self):
        """Global scope saved reply should be visible to all agents."""
        reply = make_saved_reply("Global Reply", "Test message", scope="Global")

        # Test with AGENT1
        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

        # Test with AGENT2
        frappe.set_user(AGENT2)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_global_scope_disabled_not_visible(self):
        """Global scope should be hidden when disable_saved_replies_global_scope is enabled."""
        set_hd_settings(disable_saved_replies_global_scope=1)
        reply = make_saved_reply("Global Reply", "Test message", scope="Global")

        # Agents should NOT have permission (unless owner or admin)
        frappe.set_user(AGENT1)
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=reply))

        frappe.set_user(AGENT2)
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_global_scope_visible_to_owner_when_disabled(self):
        """Owner should still see global scope reply even when global scope is disabled."""
        set_hd_settings(disable_saved_replies_global_scope=1)
        reply = make_saved_reply(
            "Global Reply", "Test message", scope="Global", owner=AGENT1
        )

        # Owner should have permission
        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

        # Non-owner should NOT have permission
        frappe.set_user(AGENT2)
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_personal_scope_visible_to_owner(self):
        """Personal scope saved reply should be visible only to owner."""
        reply = make_saved_reply(
            "Personal Reply", "Test message", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_personal_scope_not_visible_to_others(self):
        """Personal scope saved reply should NOT be visible to non-owners."""
        reply = make_saved_reply(
            "Personal Reply", "Test message", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT2)
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_team_scope_visible_to_team_members(self):
        """Team scope saved reply should be visible to team members."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        reply = make_saved_reply(
            "Team Reply", "Test message", scope="Team", teams=[TEAM_A]
        )

        # Agent1 is in Team A
        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_team_scope_not_visible_without_team_membership(self):
        """Team scope saved reply should NOT be visible to non-team members."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        reply = make_saved_reply(
            "Team Reply", "Test message", scope="Team", teams=[TEAM_A]
        )

        # Agent2 is in Team B, not Team A
        frappe.set_user(AGENT2)
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_team_scope_visible_when_restriction_disabled(self):
        """Team scope should be visible to all when team restriction is disabled."""
        set_hd_settings(restrict_tickets_by_agent_group=0)
        reply = make_saved_reply(
            "Team Reply", "Test message", scope="Team", teams=[TEAM_A]
        )

        # Even Agent2 (not in Team A) should see it
        frappe.set_user(AGENT2)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

    # ==========================================================================
    # HAS_PERMISSION TESTS
    # ==========================================================================

    def test_owner_has_permission(self):
        """Owner should always have permission to their saved reply."""
        reply = make_saved_reply(
            "My Reply", "Test message", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_system_manager_and_agent_manager_has_permission(self):
        """System Manager and Agent Manager should have permission to any saved reply."""
        reply = make_saved_reply(
            "Some Reply", "Test message", scope="Personal", owner=AGENT1
        )

        # Admin (System Manager) should have access
        frappe.set_user(ADMIN_AGENT)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_team_permission_with_restriction_enabled(self):
        """Team scope should check team membership when restriction is enabled."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        reply = make_saved_reply(
            "Team A Reply", "Test message", scope="Team", teams=[TEAM_A]
        )

        # Agent1 is in Team A - should have permission
        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

        # Agent2 is in Team B - should NOT have permission
        frappe.set_user(AGENT2)
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=reply))

    def test_team_permission_with_multiple_teams(self):
        """Reply with multiple teams should be visible to members of any team."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        reply = make_saved_reply(
            "Multi-Team Reply", "Test message", scope="Team", teams=[TEAM_A, TEAM_B]
        )

        # Agent1 is in Team A - should have permission
        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

        # Agent2 is in Team B - should have permission
        frappe.set_user(AGENT2)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=reply))

    # ==========================================================================
    # PERMISSION_QUERY TESTS (get_list visibility)
    # ==========================================================================

    def test_admin_sees_all_replies(self):
        """Admin user should see all saved replies in the list except personal replies of other users."""
        make_saved_reply("Global Reply", "Test", scope="Global")
        make_saved_reply("Personal Reply", "Test", scope="Personal")
        make_saved_reply("Personal Reply 1", "Test", scope="Personal", owner=AGENT1)
        make_saved_reply("Personal Reply 2", "Test", scope="Personal", owner=AGENT2)
        make_saved_reply("Team Reply", "Test", scope="Team", teams=[TEAM_A])

        # Admin should see all replies
        frappe.set_user(ADMIN_AGENT)
        replies = frappe.get_list("HD Saved Reply", pluck="name")
        self.assertEqual(len(replies), 3)

    def test_permission_query_includes_global_scope(self):
        """Permission query should include global scope when enabled."""
        set_hd_settings(disable_saved_replies_global_scope=0)
        global_reply = make_saved_reply("Global Reply", "Test", scope="Global")

        frappe.set_user(AGENT1)
        replies = frappe.get_list("HD Saved Reply", pluck="name")
        self.assertIn(global_reply.name, replies)

    def test_permission_query_excludes_global_when_disabled(self):
        """Permission query should exclude global scope when disabled."""
        set_hd_settings(disable_saved_replies_global_scope=1)
        make_saved_reply("Global Reply", "Test", scope="Global")
        personal_reply = make_saved_reply(
            "Personal Reply", "Test", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT1)
        replies = frappe.get_list("HD Saved Reply", pluck="name")
        # Global should not be visible, but personal should
        self.assertIn(personal_reply.name, replies)
        self.assertEqual(len([r for r in replies]), 1)  # Only personal reply visible

    def test_permission_query_includes_personal_scope_for_owner(self):
        """Permission query should include personal scope filtered by owner."""
        personal_reply = make_saved_reply(
            "Personal Reply", "Test", scope="Personal", owner=AGENT1
        )
        make_saved_reply("Agent2 Personal", "Test", scope="Personal", owner=AGENT2)

        frappe.set_user(AGENT1)
        replies = frappe.get_list(
            "HD Saved Reply", filters={"scope": "Personal"}, pluck="name"
        )
        self.assertIn(personal_reply.name, replies)
        self.assertEqual(len(replies), 1)  # Only owner's personal reply

    def test_permission_query_includes_team_scope(self):
        """Permission query should include team scope."""
        set_hd_settings(restrict_tickets_by_agent_group=0)
        team_reply = make_saved_reply(
            "Team Reply", "Test", scope="Team", teams=[TEAM_A]
        )

        frappe.set_user(AGENT1)
        replies = frappe.get_list(
            "HD Saved Reply", filters={"scope": "Team"}, pluck="name"
        )
        self.assertIn(team_reply.name, replies)

    def test_permission_query_team_filter_with_restriction(self):
        """Permission query should filter team scope by membership when restricted."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        team_a_reply = make_saved_reply(
            "Team A Reply", "Test", scope="Team", teams=[TEAM_A]
        )
        make_saved_reply("Team B Reply", "Test", scope="Team", teams=[TEAM_B])

        frappe.set_user(AGENT1)
        replies = frappe.get_list(
            "HD Saved Reply", filters={"scope": "Team"}, pluck="name"
        )
        # Agent1 is in Team A, should only see Team A reply
        self.assertIn(team_a_reply.name, replies)
        self.assertEqual(len(replies), 1)

    def test_agent_list_filter_personal_replies(self):
        """Agent should only see their own personal replies in list."""
        reply1 = make_saved_reply(
            "Agent1 Personal", "Test", scope="Personal", owner=AGENT1
        )
        make_saved_reply("Agent2 Personal", "Test", scope="Personal", owner=AGENT2)

        frappe.set_user(AGENT1)
        replies = frappe.get_list(
            "HD Saved Reply",
            filters={"scope": "Personal"},
            pluck="name",
        )
        self.assertIn(reply1.name, replies)
        self.assertEqual(len(replies), 1)

    def test_agent_list_filter_team_replies(self):
        """Agent should see team replies for their teams."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        reply_a = make_saved_reply("Team A Reply", "Test", scope="Team", teams=[TEAM_A])
        make_saved_reply("Team B Reply", "Test", scope="Team", teams=[TEAM_B])

        frappe.set_user(AGENT1)
        replies = frappe.get_list(
            "HD Saved Reply",
            filters={"scope": "Team"},
            pluck="name",
        )
        self.assertIn(reply_a.name, replies)
        self.assertEqual(len(replies), 1)

    def test_agent_list_global_replies(self):
        """Agent should see global replies when enabled."""
        set_hd_settings(disable_saved_replies_global_scope=0)
        reply = make_saved_reply("Global Reply", "Test", scope="Global")

        frappe.set_user(AGENT1)
        replies = frappe.get_list(
            "HD Saved Reply",
            filters={"scope": "Global"},
            pluck="name",
        )
        self.assertIn(reply.name, replies)

    def test_agent_list_no_global_when_disabled(self):
        """Agent should not see global replies when disabled."""
        set_hd_settings(disable_saved_replies_global_scope=1)
        make_saved_reply("Global Reply", "Test", scope="Global")

        frappe.set_user(AGENT1)
        replies = frappe.get_list(
            "HD Saved Reply",
            filters={"scope": "Global"},
            pluck="name",
        )
        self.assertEqual(len(replies), 0)

    # ==========================================================================
    # EDIT PERMISSION TESTS
    # ==========================================================================

    def test_owner_can_edit_reply(self):
        """Owner should be able to edit their saved reply."""
        reply = make_saved_reply(
            "My Reply", "Original message", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT1)
        doc = frappe.get_doc("HD Saved Reply", reply.name)
        doc.message = "Updated message"
        doc.save()  # Should not raise
        self.assertEqual(doc.message, "Updated message")

    def test_admin_can_edit_any_reply(self):
        """Admin should be able to edit any saved reply."""
        reply = make_saved_reply(
            "Agent Reply", "Original message", scope="Personal", owner=AGENT1
        )

        frappe.set_user(ADMIN_AGENT)
        doc = frappe.get_doc("HD Saved Reply", reply.name)
        doc.message = "Admin updated"
        doc.save()  # Should not raise
        self.assertEqual(doc.message, "Admin updated")

    def test_non_owner_cannot_edit_personal_reply(self):
        """Non-owner agent should not be able to edit another's personal reply."""
        reply = make_saved_reply(
            "Agent1 Personal", "Original message", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT2)
        doc = frappe.get_doc("HD Saved Reply", reply.name)
        doc.message = "Agent2 trying to edit"
        with self.assertRaises(frappe.PermissionError):
            doc.save()

    def test_non_team_member_cannot_edit_team_reply(self):
        """Non-team member should not be able to edit team scope reply."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        reply = make_saved_reply(
            "Team A Reply",
            "Original message",
            scope="Team",
            teams=[TEAM_A],
            owner=AGENT1,
        )

        # Agent2 is in Team B, not Team A
        frappe.set_user(AGENT2)
        doc = frappe.get_doc("HD Saved Reply", reply.name)
        doc.message = "Agent2 trying to edit"
        with self.assertRaises(frappe.PermissionError):
            doc.save()

    # ==========================================================================
    # COMBINED SETTINGS TESTS
    # ==========================================================================

    def test_both_restrictions_enabled(self):
        """Test behavior when both restriction flags are enabled."""
        set_hd_settings(
            restrict_tickets_by_agent_group=1, disable_saved_replies_global_scope=1
        )

        global_reply = make_saved_reply("Global Reply", "Test", scope="Global")
        team_a_reply = make_saved_reply(
            "Team A Reply", "Test", scope="Team", teams=[TEAM_A]
        )
        personal_reply = make_saved_reply(
            "Personal Reply", "Test", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT1)
        # Agent1: should NOT see global (disabled), SHOULD see Team A, SHOULD see personal
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=global_reply))
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=team_a_reply))
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=personal_reply))

        frappe.set_user(AGENT2)
        # Agent2: should NOT see global (disabled), should NOT see Team A (not member)
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=global_reply))
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=team_a_reply))

    def test_no_team_membership_with_restriction(self):
        """Agent with no team membership gets limited access when restriction enabled."""
        # Create agent with no team
        no_team_agent = "saved_reply_no_team@test.com"
        make_user(no_team_agent, "No Team Agent", ["Agent"])
        make_agent(no_team_agent)

        set_hd_settings(restrict_tickets_by_agent_group=1)

        team_reply = make_saved_reply(
            "Team Reply", "Test", scope="Team", teams=[TEAM_A]
        )
        global_reply = make_saved_reply("Global Reply", "Test", scope="Global")
        personal_reply = make_saved_reply(
            "Personal Reply", "Test", scope="Personal", owner=no_team_agent
        )

        frappe.set_user(no_team_agent)
        # Agent with no team should NOT see team replies
        self.assertFalse(frappe.has_permission("HD Saved Reply", doc=team_reply))
        # Should see global (if enabled)
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=global_reply))
        # Should see their own personal
        self.assertTrue(frappe.has_permission("HD Saved Reply", doc=personal_reply))

    # ==========================================================================
    # GET_DOC VISIBILITY TESTS (using permission query)
    # ==========================================================================

    def test_get_doc_global_scope_visible(self):
        """frappe.get_doc should work for global scope reply."""
        reply = make_saved_reply("Global Reply", "Test", scope="Global")

        frappe.set_user(AGENT1)
        doc = frappe.get_doc("HD Saved Reply", reply.name)
        self.assertEqual(doc.title, "Global Reply")

    def test_get_doc_personal_scope_owner(self):
        """Owner should be able to get_doc their personal reply."""
        reply = make_saved_reply(
            "Personal Reply", "Test", scope="Personal", owner=AGENT1
        )

        frappe.set_user(AGENT1)
        doc = frappe.get_doc("HD Saved Reply", reply.name)
        self.assertEqual(doc.title, "Personal Reply")

    def test_get_doc_team_scope_member(self):
        """Team member should be able to get_doc team reply."""
        set_hd_settings(restrict_tickets_by_agent_group=1)
        reply = make_saved_reply("Team Reply", "Test", scope="Team", teams=[TEAM_A])

        frappe.set_user(AGENT1)
        doc = frappe.get_doc("HD Saved Reply", reply.name)
        self.assertEqual(doc.title, "Team Reply")

    def test_get_list_respects_permission_query(self):
        """get_list should respect permission_query filtering."""
        set_hd_settings(restrict_tickets_by_agent_group=1)

        # Create replies with different scopes
        global_reply = make_saved_reply("Global", "Test", scope="Global")
        personal_agent1 = make_saved_reply(
            "Personal A1", "Test", scope="Personal", owner=AGENT1
        )
        personal_agent2 = make_saved_reply(
            "Personal A2", "Test", scope="Personal", owner=AGENT2
        )
        team_a_reply = make_saved_reply("Team A", "Test", scope="Team", teams=[TEAM_A])
        team_b_reply = make_saved_reply("Team B", "Test", scope="Team", teams=[TEAM_B])

        # Agent1 should see: global, their personal, Team A
        frappe.set_user(AGENT1)
        replies = frappe.get_list("HD Saved Reply", pluck="name")
        self.assertIn(global_reply.name, replies)
        self.assertIn(personal_agent1.name, replies)
        self.assertNotIn(personal_agent2.name, replies)
        self.assertIn(team_a_reply.name, replies)
        self.assertNotIn(team_b_reply.name, replies)

    # ==========================================================================
    # STORED OWNER AND SCOPE TESTS
    # ==========================================================================

    def stored(self, name: str) -> dict:
        return frappe.db.get_value(
            "HD Saved Reply", name, ["owner", "scope", "message"], as_dict=True
        )

    def test_non_owner_cannot_change_personal_reply(self):
        reply = make_saved_reply(
            "Agent1 Private", "Private message", scope="Personal", owner=AGENT1
        )
        before = self.stored(reply.name)
        changes = {
            "owner": {"owner": AGENT2},
            "team scope": {"scope": "Team"},
            "global scope": {"scope": "Global"},
        }
        for case, values in changes.items():
            with self.subTest(case=case):
                with self.assertRaises(frappe.PermissionError):
                    set_value_as(AGENT2, "HD Saved Reply", reply.name, values)
                self.assertEqual(self.stored(reply.name), before)

    def test_non_owner_cannot_rename_personal_reply(self):
        reply = make_saved_reply(
            "Agent1 Named", "Private message", scope="Personal", owner=AGENT1
        )
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            rename_doc_as(AGENT2, "HD Saved Reply", reply.name, "Renamed Reply")

        self.assertTrue(frappe.db.exists("HD Saved Reply", reply.name))
        self.assertFalse(frappe.db.exists("HD Saved Reply", "Renamed Reply"))
        self.assertEqual(self.stored(reply.name).owner, AGENT1)

    def test_reply_that_does_not_exist_is_refused(self):
        doc = frappe.get_doc(
            {
                "doctype": "HD Saved Reply",
                "name": "No Such Reply",
                "title": "No Such Reply",
                "owner": AGENT2,
                "scope": "Personal",
            }
        )
        for ptype in ("read", "write", "delete"):
            with self.subTest(ptype=ptype):
                self.assertFalse(has_permission(doc, ptype=ptype, user=AGENT2))
        self.assertTrue(has_permission(doc, ptype="create", user=AGENT2))

    def test_duplicate_of_global_reply_is_owned_by_duplicator(self):
        """As the saved replies list duplicates a reply."""
        reply = make_saved_reply("Global Original", "Shared message", scope="Global")
        frappe.set_user(AGENT2)
        data = client_get("HD Saved Reply", reply.name)
        frappe.set_user("Administrator")

        copy = insert_as(AGENT2, {**data, "title": "Global Duplicate"})

        self.assertEqual(copy["name"], "Global Duplicate")
        self.assertEqual(self.stored("Global Duplicate").owner, AGENT2)
        self.assertEqual(self.stored(reply.name).owner, ADMIN_AGENT)

    def test_upload_to_unsaved_reply_is_allowed(self):
        from frappe.handler import check_write_permission

        frappe.set_user(AGENT2)
        check_write_permission("HD Saved Reply", "new-hd-saved-reply-1")

    def test_owner_can_rescope_reply(self):
        reply = make_saved_reply(
            "Agent1 Promoted", "Message", scope="Personal", owner=AGENT1
        )
        set_value_as(AGENT1, "HD Saved Reply", reply.name, {"scope": "Global"})
        self.assertEqual(self.stored(reply.name).scope, "Global")

    def test_owner_match_ignores_case(self):
        reply = make_saved_reply(
            "Agent1 Upper", "Message", scope="Personal", owner=AGENT1.upper()
        )
        frappe.set_user(AGENT1)
        self.assertTrue(frappe.has_permission("HD Saved Reply", "write", doc=reply))

    def test_non_owner_cannot_edit_or_delete_shared_reply(self):
        replies = {
            "global": make_saved_reply(
                "Agent1 Global", "Original", scope="Global", owner=AGENT1
            ),
            "team": make_saved_reply(
                "Agent1 Team", "Original", scope="Team", teams=[TEAM_A], owner=AGENT1
            ),
        }
        for scope, reply in replies.items():
            with self.subTest(scope=scope):
                self.assertTrue(has_permission(reply, "read", AGENT2))
                for ptype in ("write", "delete", "share"):
                    self.assertFalse(has_permission(reply, ptype, AGENT2))
                with self.assertRaises(frappe.PermissionError):
                    set_value_as(
                        AGENT2, "HD Saved Reply", reply.name, {"message": "Edited"}
                    )
                with self.assertRaises(frappe.PermissionError):
                    delete_doc_as(AGENT2, "HD Saved Reply", reply.name)
                self.assertEqual(self.stored(reply.name).message, "Original")

    def test_owner_and_manager_edit_shared_reply(self):
        reply = make_saved_reply(
            "Agent1 Global Edit", "Original", scope="Global", owner=AGENT1
        )
        set_value_as(AGENT1, "HD Saved Reply", reply.name, {"message": "By owner"})
        self.assertEqual(self.stored(reply.name).message, "By owner")
        set_value_as(
            ADMIN_AGENT, "HD Saved Reply", reply.name, {"message": "By manager"}
        )
        self.assertEqual(self.stored(reply.name).message, "By manager")

    def test_invalid_action_message_escapes_what_it_echoes(self):
        # The desk renders the error as HTML
        cases = (
            ("Add Tag", 'x"<b>y</b>', "x&quot;&lt;b&gt;y&lt;/b&gt;"),
            ('<img src=x onerror="1">', "v", "&lt;img src=x onerror=&quot;1&quot;&gt;"),
        )
        for action_type, value, escaped in cases:
            with self.subTest(action_type=action_type):
                doc = frappe.get_doc(
                    {
                        "doctype": "HD Saved Reply",
                        "title": "Escaped Action",
                        "message": "Test",
                        "scope": "Global",
                        "actions": [{"action_type": action_type, "value": value}],
                    }
                )
                with self.assertRaises(frappe.ValidationError) as ctx:
                    doc.insert(ignore_permissions=True)
                message = str(ctx.exception)
                self.assertIn(escaped, message)
                self.assertNotIn("<", message)
                self.assertNotIn('"', message)

    def test_private_media_in_the_message_is_refused(self):
        """A pasted image uploads as a private file, which recipients can't load."""
        for media in (
            '<img src="/private/files/pasted.png">',
            '<img src="https://helpdesk.example.com/private/files/pasted.png">',
            '<img src="/private/./files/pasted.png">',
            '<video><source src="/private/files/clip.mp4"></video>',
            '<video poster="/private/files/frame.png"></video>',
            '<img src="/%70rivate/files/encoded.png">',
            '<img src="/%2570rivate/files/twice.png">',
            '<img src="/&#112;rivate/files/entity.png">',
            '<img src="/PRIVATE/files/upper.png">',
            '<img src="\\private\\files\\backslash.png">',
            '<img src="/pri\tvate/files/tab.png">',
            '<img src="/pri&#9;vate/files/tab-entity.png">',
            '<img src="/pri&#10;vate/files/newline.png">',
            # what survives the sanitizer that runs first (object, embed, SVG
            # images, a repeated attribute and an &#92; escape, now "[bad url]", don't)
            '<audio src="/private/files/clip.mp3"></audio>',
            '<table background="/private/files/bg.png"><tr><td>x</td></tr></table>',
            '<p style="background-image:url(/\\70 rivate/files/bg.png)">x</p>',
            '<style>@import "/private/files/sheet.css";</style>',
        ):
            with self.subTest(media=media):
                with self.assertRaises(frappe.ValidationError) as ctx:
                    make_saved_reply("Private Media", f"<p>Hi</p>{media}")
                self.assertIn("private files", str(ctx.exception))

    def test_private_media_added_to_an_existing_reply_is_refused(self):
        reply = make_saved_reply("Edited Reply", "<p>Hi</p>")
        reply.message = '<p>Hi</p><img src="/private/files/pasted.png">'
        with self.assertRaises(frappe.ValidationError) as ctx:
            reply.save(ignore_permissions=True)
        self.assertIn("private files", str(ctx.exception))
        self.assertEqual(self.stored(reply.name).message, "<p>Hi</p>")

    def test_public_media_and_links_to_private_files_are_saved(self):
        message = (
            '<p>See <a href="/private/files/guide.pdf">the guide</a></p>'
            '<img src="/files/logo.png">'
            # an Outlook paste: the word in a font's name, escapes in another
            "<p style=\"font-family: 'Private Sans', \\5FAE\\8F6F\\96C5\\9ED1\">x</p>"
        )
        reply = make_saved_reply("Public Media", message)
        self.assertIn('src="/files/logo.png"', self.stored(reply.name).message)

    def test_older_reply_with_private_media_saves_when_its_message_is_unchanged(self):
        reply = make_saved_reply("Older Reply", "<p>Hi</p>")
        # saved before private media were refused
        frappe.db.set_value(
            "HD Saved Reply",
            reply.name,
            "message",
            '<img src="/private/files/old.png">',
        )
        reply.reload()
        reply.scope = "Personal"
        reply.save(ignore_permissions=True)
        self.assertEqual(self.stored(reply.name).scope, "Personal")

    def tearDown(self):
        frappe.set_user("Administrator")
