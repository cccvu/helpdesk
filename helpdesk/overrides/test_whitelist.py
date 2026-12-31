import importlib
import inspect
import pkgutil
from pathlib import Path

import frappe
from frappe.tests.utils import FrappeTestCase

import helpdesk.overrides

# Every path under which /api/method reaches a module-level whitelisted
# function of this app, imported names included, and every whitelisted method
# of a class the app defines (Module.Class.method; run_doc_method reaches it).
# Add a path only after reviewing the permission checks of what it calls. A
# class method that acts on the stored record calls reload_stored first; one
# that acts on the unsaved form (a form button's) must not.
REVIEWED = frozenset(
    {
        "helpdesk.api.agent.sent_invites",
        "helpdesk.api.agent_home.agent_home.get_agent_tickets",
        "helpdesk.api.agent_home.agent_home.get_avg_first_response_time",
        "helpdesk.api.agent_home.agent_home.get_avg_resolution_time",
        "helpdesk.api.agent_home.agent_home.get_avg_time_metrics",
        "helpdesk.api.agent_home.agent_home.get_dashboard",
        "helpdesk.api.agent_home.agent_home.get_pending_tickets",
        "helpdesk.api.agent_home.agent_home.get_recent_activity",
        "helpdesk.api.agent_home.agent_home.get_recent_feedback",
        "helpdesk.api.article.get_article_stats",
        "helpdesk.api.article.search",
        "helpdesk.api.assignment_rule.get_assignment_rules_list",
        "helpdesk.api.auth.get_current_user_email_info",
        "helpdesk.api.auth.get_user",
        "helpdesk.api.config.get_config",
        "helpdesk.api.contact.create_contact",
        "helpdesk.api.contact.delete_contact",
        "helpdesk.api.contact.edit_contact",
        "helpdesk.api.contact.get_contact_info",
        "helpdesk.api.contact.invite_by_email",
        "helpdesk.api.contact.search_contacts",
        "helpdesk.api.customer.create_contact",
        "helpdesk.api.customer.create_customer",
        "helpdesk.api.customer.delete_customer",
        "helpdesk.api.customer_portal_notice.dismiss_notice",
        "helpdesk.api.customer_portal_notice.restore_ticket_access",
        "helpdesk.api.dashboard.get_dashboard_data",
        "helpdesk.api.doc.get_filterable_fields",
        "helpdesk.api.doc.get_list_data",
        "helpdesk.api.doc.get_quick_filters",
        "helpdesk.api.doc.remove_assignments",
        "helpdesk.api.doc.sort_options",
        "helpdesk.api.general.get_translations",
        "helpdesk.api.knowledge_base.create_category",
        "helpdesk.api.knowledge_base.delete_articles",
        "helpdesk.api.knowledge_base.get_article",
        "helpdesk.api.knowledge_base.get_categories",
        "helpdesk.api.knowledge_base.get_category_articles",
        "helpdesk.api.knowledge_base.get_category_title",
        "helpdesk.api.knowledge_base.get_general_category",
        "helpdesk.api.knowledge_base.increment_views",
        "helpdesk.api.knowledge_base.merge_category",
        "helpdesk.api.knowledge_base.move_to_category",
        "helpdesk.api.onboarding.get_first_ticket",
        "helpdesk.api.onboarding.get_general_category_id",
        "helpdesk.api.onboarding.get_welcome_ticket",
        "helpdesk.api.onboarding.mark_persona_captured",
        "helpdesk.api.saved_replies.apply_saved_reply_actions",
        "helpdesk.api.saved_replies.get_rendered_saved_reply",
        "helpdesk.api.saved_replies.update_tags",
        "helpdesk.api.search.get_filter_options",
        "helpdesk.api.search.search",
        "helpdesk.api.session.get_users",
        "helpdesk.api.settings.email.create_email_account",
        "helpdesk.api.settings.email_notifications.get_data",
        "helpdesk.api.settings.email_notifications.update_acknowledgement",
        "helpdesk.api.settings.email_notifications.update_reply_to_agents",
        "helpdesk.api.settings.email_notifications.update_reply_via_agent",
        "helpdesk.api.settings.email_notifications.update_share_feedback",
        "helpdesk.api.settings.field_dependency.create_update_field_dependency",
        "helpdesk.api.settings.field_dependency.get_field_dependency",
        "helpdesk.api.tags.add_tag",
        "helpdesk.api.tags.remove_tag",
        "helpdesk.api.tags.update_tags",
        "helpdesk.api.ticket.bulk_reply",
        "helpdesk.api.ticket.delete_ticket",
        "helpdesk.api.ticket_analytics.get_ticket_analytics",
        "helpdesk.api.ticket_stats.get_avg_first_response_time",
        "helpdesk.api.ticket_stats.get_avg_resolution_time",
        "helpdesk.api.ticket_stats.get_feedback_received",
        "helpdesk.api.ticket_stats.get_sla_violations",
        "helpdesk.api.ticket_stats.get_ticket_stats",
        "helpdesk.extends.data_import.bulk_insert",
        "helpdesk.extends.data_import.upload_file",
        "helpdesk.helpdesk.doctype.hd_agent.hd_agent.update_agent_role",
        "helpdesk.helpdesk.doctype.hd_article.hd_article.HDArticle.set_feedback",
        "helpdesk.helpdesk.doctype.hd_customer.hd_customer.HDCustomer.add_contacts",
        "helpdesk.helpdesk.doctype.hd_customer.hd_customer.HDCustomer.get_contacts",
        "helpdesk.helpdesk.doctype.hd_customer.hd_customer.HDCustomer.get_pending_invites",
        "helpdesk.helpdesk.doctype.hd_customer.hd_customer.invite_by_email",
        "helpdesk.helpdesk.doctype.hd_notification.utils.clear",
        "helpdesk.helpdesk.doctype.hd_service_holiday_list.hd_service_holiday_list.HDServiceHolidayList.clear_table",
        "helpdesk.helpdesk.doctype.hd_service_holiday_list.hd_service_holiday_list.HDServiceHolidayList.get_weekly_off_dates",
        "helpdesk.helpdesk.doctype.hd_service_holiday_list.hd_service_holiday_list.get_events",
        "helpdesk.helpdesk.doctype.hd_settings.helpers.get_banner_msg",
        "helpdesk.helpdesk.doctype.hd_team.hd_team.get_team_members",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_navigation_tickets",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_one",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_recent_similar_tickets",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_template",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_ticket_activities",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_ticket_assignees",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_ticket_contact",
        "helpdesk.helpdesk.doctype.hd_ticket.api.get_ticket_customizations",
        "helpdesk.helpdesk.doctype.hd_ticket.api.merge_ticket",
        "helpdesk.helpdesk.doctype.hd_ticket.api.new",
        "helpdesk.helpdesk.doctype.hd_ticket.api.show_outside_hours_banner",
        "helpdesk.helpdesk.doctype.hd_ticket.api.split_ticket",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.assign_agent",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.create_communication_via_contact",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.mark_seen",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.new_comment",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.reply_via_agent",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.assign",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.clear_notifications",
        "helpdesk.helpdesk.doctype.hd_ticket_comment.hd_ticket_comment.get_preset_emojis",
        "helpdesk.helpdesk.doctype.hd_ticket_comment.hd_ticket_comment.get_reactions",
        "helpdesk.helpdesk.doctype.hd_ticket_comment.hd_ticket_comment.toggle_reaction",
        "helpdesk.helpdesk.doctype.hd_ticket_template.api.get_one",
        "helpdesk.helpdesk.report.ticket_search_analysis.ticket_search_analysis.search",
        "helpdesk.integrations.erpnext.api.get_sync_info",
        "helpdesk.integrations.erpnext.api.sync_hd_erpnext_customers",
        "helpdesk.overrides.document._ClientRename.rename",
        "helpdesk.overrides.document.rename_doc",
        "helpdesk.overrides.file.HelpdeskFile.optimize_file",
        "helpdesk.overrides.file.zip_files",
        "helpdesk.overrides.workspace.duplicate_page",
        "helpdesk.search.build_index",
        "helpdesk.setup.welcome_ticket.add_assign",
        "helpdesk.www.helpdesk.index.get_context_for_dev",
        "helpdesk.www.helpdesk.index.is_fc_site",
    }
)

# Test modules ship with the app and /api/method imports them too, so each
# whitelisted function they bind is reachable under their path as well.
TEST_MODULE_PATHS = frozenset(
    {
        "helpdesk.api.agent_home.test_agent_home.get_agent_tickets",
        "helpdesk.api.agent_home.test_agent_home.get_avg_first_response_time",
        "helpdesk.api.agent_home.test_agent_home.get_avg_resolution_time",
        "helpdesk.api.agent_home.test_agent_home.get_avg_time_metrics",
        "helpdesk.api.agent_home.test_agent_home.get_dashboard",
        "helpdesk.api.agent_home.test_agent_home.get_pending_tickets",
        "helpdesk.api.agent_home.test_agent_home.get_recent_activity",
        "helpdesk.api.agent_home.test_agent_home.get_recent_feedback",
        "helpdesk.api.test_contact.delete_contact",
        "helpdesk.api.test_doc.create_category",
        "helpdesk.api.test_doc.get_general_category_id",
        "helpdesk.api.test_email_notifications.update_acknowledgement",
        "helpdesk.api.test_email_notifications.update_reply_to_agents",
        "helpdesk.api.test_email_notifications.update_reply_via_agent",
        "helpdesk.api.test_email_notifications.update_share_feedback",
        "helpdesk.api.test_onboarding.mark_persona_captured",
        "helpdesk.api.test_tags.add_tag",
        "helpdesk.api.test_tags.update_tags",
        "helpdesk.api.test_ticket_analytics.get_ticket_analytics",
        "helpdesk.api.test_ticket_stats.get_feedback_received",
        "helpdesk.api.test_ticket_stats.get_ticket_stats",
        "helpdesk.extends.test_assignment_rule.get_assignment_rules_list",
        "helpdesk.extends.test_dashboard_widgets.create_dashboard_chart",
        "helpdesk.extends.test_dashboard_widgets.create_number_card",
        "helpdesk.extends.test_dashboard_widgets.create_report_chart",
        "helpdesk.extends.test_workspace.duplicate_page",
        "helpdesk.extends.test_workspace.savedocs",
        "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.client_insert",
        "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.client_rename_doc",
        "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.client_set_value",
        "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.get_user",
        "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.sent_invites",
        "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.share_add",
        "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.update_agent_role",
        "helpdesk.helpdesk.doctype.hd_article.test_hd_article.get_article",
        "helpdesk.helpdesk.doctype.hd_article_category.test_hd_article_category.create_category",
        "helpdesk.helpdesk.doctype.hd_article_category.test_hd_article_category.get_general_category_id",
        "helpdesk.helpdesk.doctype.hd_email_feedback.test_hd_email_feedback.accept",
        "helpdesk.helpdesk.doctype.hd_form_script.test_hd_form_script.client_set_value",
        "helpdesk.helpdesk.doctype.hd_form_script.test_hd_form_script.get_field_dependency",
        "helpdesk.helpdesk.doctype.hd_form_script.test_hd_form_script.get_template",
        "helpdesk.helpdesk.doctype.hd_form_script.test_hd_form_script.get_ticket",
        "helpdesk.helpdesk.doctype.hd_notification.test_hd_notification.clear",
        "helpdesk.helpdesk.doctype.hd_notification.test_hd_notification.client_get",
        "helpdesk.helpdesk.doctype.hd_notification.test_hd_notification.client_get_count",
        "helpdesk.helpdesk.doctype.hd_notification.test_hd_notification.client_get_list",
        "helpdesk.helpdesk.doctype.hd_notification.test_hd_notification.toggle_reaction",
        "helpdesk.helpdesk.doctype.hd_saved_reply.test_hd_saved_reply.client_get",
        "helpdesk.helpdesk.doctype.hd_saved_reply.test_hd_saved_reply_actions.apply_saved_reply_actions",
        "helpdesk.helpdesk.doctype.hd_saved_reply.test_hd_saved_reply_actions.get_rendered_saved_reply",
        "helpdesk.helpdesk.doctype.hd_team.test_hd_team.client_get",
        "helpdesk.helpdesk.doctype.hd_team.test_hd_team.client_get_list",
        "helpdesk.helpdesk.doctype.hd_team.test_hd_team.get_team_members",
        "helpdesk.helpdesk.doctype.hd_ticket.test_hd_ticket.bulk_reply",
        "helpdesk.helpdesk.doctype.hd_ticket.test_hd_ticket.get_ticket_activities",
        "helpdesk.helpdesk.doctype.hd_ticket.test_hd_ticket.merge_ticket",
        "helpdesk.helpdesk.doctype.hd_ticket.test_hd_ticket.new",
        "helpdesk.helpdesk.doctype.hd_ticket.test_hd_ticket.show_outside_hours_banner",
        "helpdesk.helpdesk.doctype.hd_ticket.test_hd_ticket.split_ticket",
        "helpdesk.helpdesk.doctype.hd_ticket_comment.test_hd_ticket_comment.get_reactions",
        "helpdesk.helpdesk.doctype.hd_ticket_comment.test_hd_ticket_comment.merge_ticket",
        "helpdesk.helpdesk.doctype.hd_ticket_comment.test_hd_ticket_comment.remove",
        "helpdesk.helpdesk.doctype.hd_ticket_comment.test_hd_ticket_comment.toggle_reaction",
        "helpdesk.helpdesk.doctype.hd_ticket_template.test_hd_ticket_template.client_get",
        "helpdesk.helpdesk.doctype.hd_ticket_template.test_hd_ticket_template.get_one",
        "helpdesk.helpdesk.doctype.hd_ticket_template.test_hd_ticket_template.get_ticket_customizations",
        "helpdesk.helpdesk.doctype.hd_view.test_hd_view.get_navigation_tickets",
        "helpdesk.test_search.build_index",
        "helpdesk.test_search_sqlite.get_filter_options",
        "helpdesk.test_search_sqlite.search",
        "helpdesk.test_utils.create_update_field_dependency",
    }
)


# The paths, here and in TEST_MODULE_PATHS, that Guest may call too (allow_guest).
GUEST = frozenset(
    {
        "helpdesk.api.config.get_config",
        "helpdesk.api.general.get_translations",
        "helpdesk.api.knowledge_base.get_article",
        "helpdesk.extends.data_import.upload_file",
        "helpdesk.helpdesk.doctype.hd_article.test_hd_article.get_article",
        "helpdesk.helpdesk.doctype.hd_email_feedback.test_hd_email_feedback.accept",
        "helpdesk.www.helpdesk.index.get_context_for_dev",
    }
)


# Frappe's default for a whitelisted function, sorted.
ALL_METHODS = ("DELETE", "GET", "POST", "PUT")
GET, POST, PUT, POST_PUT = ("GET",), ("POST",), ("PUT",), ("POST", "PUT")

# The HTTP methods of every path, here and in TEST_MODULE_PATHS, that does not
# allow ALL_METHODS. Update only after reviewing what each allowed method does.
METHODS = {
    "helpdesk.api.contact.edit_contact": POST,
    "helpdesk.api.contact.get_contact_info": GET,
    "helpdesk.api.contact.invite_by_email": POST,
    "helpdesk.api.contact.search_contacts": GET,
    "helpdesk.api.customer_portal_notice.dismiss_notice": POST,
    "helpdesk.api.customer_portal_notice.restore_ticket_access": POST,
    "helpdesk.api.general.get_translations": GET,
    "helpdesk.api.onboarding.mark_persona_captured": POST,
    "helpdesk.api.saved_replies.apply_saved_reply_actions": POST,
    "helpdesk.api.settings.email_notifications.get_data": GET,
    "helpdesk.api.settings.email_notifications.update_acknowledgement": PUT,
    "helpdesk.api.settings.email_notifications.update_reply_to_agents": PUT,
    "helpdesk.api.settings.email_notifications.update_reply_via_agent": PUT,
    "helpdesk.api.settings.email_notifications.update_share_feedback": PUT,
    "helpdesk.api.test_email_notifications.update_acknowledgement": PUT,
    "helpdesk.api.test_email_notifications.update_reply_to_agents": PUT,
    "helpdesk.api.test_email_notifications.update_reply_via_agent": PUT,
    "helpdesk.api.test_email_notifications.update_share_feedback": PUT,
    "helpdesk.api.test_onboarding.mark_persona_captured": POST,
    "helpdesk.extends.test_workspace.savedocs": POST_PUT,
    "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.client_insert": POST_PUT,
    "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.client_rename_doc": POST_PUT,
    "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.client_set_value": POST_PUT,
    "helpdesk.helpdesk.doctype.hd_customer.hd_customer.invite_by_email": POST,
    "helpdesk.helpdesk.doctype.hd_email_feedback.test_hd_email_feedback.accept": POST_PUT,
    "helpdesk.helpdesk.doctype.hd_form_script.test_hd_form_script.client_set_value": POST_PUT,
    "helpdesk.helpdesk.doctype.hd_saved_reply.test_hd_saved_reply_actions.apply_saved_reply_actions": POST,
    "helpdesk.overrides.document.rename_doc": POST_PUT,
    "helpdesk.search.build_index": POST,
    "helpdesk.test_search.build_index": POST,
    "helpdesk.www.helpdesk.index.get_context_for_dev": POST,
}

# The paths whose Guest input Frappe leaves unsanitized (xss_safe).
XSS_SAFE = frozenset()


def class_members(cls):
    """The class's own members, with static and class methods unwrapped to the
    function that frappe.whitelist records."""
    return [
        (
            name,
            value.__func__ if isinstance(value, (staticmethod, classmethod)) else value,
        )
        for name, value in vars(cls).items()
    ]


class TestOverridesBindNoWhitelistedFunction(FrappeTestCase):
    """Frappe allows a whitelisted function under any module path it is bound
    to, so an override module that binds the function it wraps at module level
    exposes it, unchecked, as a method of the override module."""

    def test_no_override_module_binds_a_whitelisted_function_of_another(self):
        bound = []
        for info in pkgutil.iter_modules(helpdesk.overrides.__path__):
            name = f"{helpdesk.overrides.__name__}.{info.name}"
            module = importlib.import_module(name)
            for attr, value in vars(module).items():
                if (
                    inspect.isfunction(value)
                    and value in frappe.whitelisted
                    and value.__module__ != name
                ):
                    bound.append(f"{name}.{attr}")
        self.assertEqual(bound, [])


class TestClassMembers(FrappeTestCase):
    def test_static_and_class_methods_are_unwrapped(self):
        class Sample:
            def plain(self):
                pass

            @staticmethod
            def static():
                pass

            @classmethod
            def of_class(cls):
                pass

        members = dict(class_members(Sample))
        self.assertIs(members["plain"], Sample.plain)
        self.assertIs(members["static"], Sample.static)
        self.assertIs(members["of_class"], Sample.of_class.__func__)


class TestEveryWhitelistedPathIsReviewed(FrappeTestCase):
    def test_whitelisted_paths_match_the_reviewed_lists(self):
        root = Path(helpdesk.__file__).parent
        found, in_tests, guest, xss_safe = set(), set(), set(), set()
        methods = {}
        # Files, not pkgutil: api/settings has no __init__.py. Every module, as
        # one may import an endpoint without ever saying "whitelist".
        for path in root.rglob("*.py"):
            parts = path.relative_to(root.parent).with_suffix("").parts
            is_test = (
                parts[-1].startswith("test_")
                or parts[-1].endswith("_test")
                or "tests" in parts
            )
            if parts[-1] == "__init__":
                parts = parts[:-1]
            name = ".".join(parts)
            functions = []
            for attr, value in vars(importlib.import_module(name)).items():
                if inspect.isfunction(value):
                    functions.append((f"{name}.{attr}", value))
                elif inspect.isclass(value) and value.__module__ == name:
                    functions += [
                        (f"{name}.{attr}.{method}", fn)
                        for method, fn in class_members(value)
                        if inspect.isfunction(fn)
                    ]
            for endpoint, fn in functions:
                if fn in frappe.whitelisted:
                    (in_tests if is_test else found).add(endpoint)
                    if fn in frappe.guest_methods:
                        guest.add(endpoint)
                    if fn in frappe.xss_safe_methods:
                        xss_safe.add(endpoint)
                    allowed = frappe.allowed_http_methods_for_whitelisted_func[fn]
                    allowed = tuple(sorted({m.upper() for m in allowed}))
                    if allowed != ALL_METHODS:
                        methods[endpoint] = allowed
        for label, actual, reviewed in (
            ("REVIEWED", found, REVIEWED),
            ("TEST_MODULE_PATHS", in_tests, TEST_MODULE_PATHS),
            ("GUEST", guest, GUEST),
            ("XSS_SAFE", xss_safe, XSS_SAFE),
            ("METHODS", set(methods.items()), set(METHODS.items())),
        ):
            new = "".join(f"\n  {p}" for p in sorted(actual - reviewed))
            stale = "".join(f"\n  {p}" for p in sorted(reviewed - actual))
            self.assertTrue(
                actual == reviewed,
                f"The whitelisted endpoints differ from {label}. Review the "
                "permission checks and HTTP methods of each new or changed one "
                "(a class method that acts on the stored record calls "
                f"reload_stored first), then update {label} and drop each stale entry."
                f"\nNew, unreviewed:{new}\nStale:{stale}",
            )
