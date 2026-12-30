app_name = "helpdesk"
app_title = "Helpdesk"
app_publisher = "Frappe Technologies"
app_description = "Customer Service Software"
app_icon = "octicon octicon-file-directory"
app_color = "grey"
app_email = "hello@frappe.io"
app_license = "AGPLv3"
required_apps = ["telephony"]
require_type_annotated_api_methods = True

add_to_apps_screen = [
    {
        "name": "helpdesk",
        "logo": "/assets/helpdesk/desk/favicon.svg",
        "title": "Helpdesk",
        "route": "/helpdesk",
        "has_permission": "helpdesk.api.permission.has_app_permission",
    }
]

# Escapes what Frappe v15's /app writes into HTML unescaped (tag, Kanban column
# and record names, user names); each piece names when it can go.
app_include_js = ["frappe_v15_escapes.bundle.js"]

get_site_info = "helpdesk.activation.get_site_info"

after_install = "helpdesk.setup.install.after_install"
after_migrate = [
    "helpdesk.search.build_index_in_background",
    "helpdesk.search.download_corpus",
]

# Full Text Search
# ------------------

sqlite_search = ["helpdesk.search_sqlite.HelpdeskSearch"]

scheduler_events = {
    "all": [
        "helpdesk.search.build_index_if_not_exists",
        "helpdesk.search.download_corpus",
    ],
    "daily": [
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.close_tickets_after_n_days"
    ],
    "hourly_long": [
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.update_sla_status_in_ticket"
    ],
}


website_route_rules = [
    {
        "from_route": "/helpdesk/<path:app_path>",
        "to_route": "helpdesk",
    },
]

user_invitation = {
    "allowed_roles": {
        "Agent Manager": [
            "Agent",
            "Agent Manager",
            "HD Customer",
            "HD Customer Manager",
        ],
        "System Manager": [
            "Agent",
            "Agent Manager",
            "System Manager",
            "HD Customer",
            "HD Customer Manager",
        ],
    },
    "after_accept": "helpdesk.helpdesk.hooks.user_invitation.after_accept",
    "extra_invite_params": ["customer", "contact"],
}

doc_events = {
    "*": {
        "validate": "helpdesk.extends.attach_field.validate_private_attachments",
        "before_validate": [
            "helpdesk.extends.document.sanitize_html_fields",
            "helpdesk.extends.labels.check_user_tags",
            "helpdesk.extends.document.check_row_parent",
            "helpdesk.extends.workspace.check_workspace_row",
        ],
        "before_save": "helpdesk.extends.document.sanitize_html_fields",
        "on_trash": "helpdesk.extends.workspace.check_workspace_row",
    },
    "Assignment Rule": {
        "before_rename": "helpdesk.extends.assignment_rule.on_assignment_rule_before_rename",
        "on_trash": "helpdesk.extends.assignment_rule.on_assignment_rule_trash",
        "validate": "helpdesk.extends.assignment_rule.on_assignment_rule_validate",
    },
    "Communication": {
        "before_validate": "helpdesk.extends.communication.validate_recipients",
    },
    "HD Ticket": {
        "on_update": "helpdesk.extends.assignment_rule.pin_assignment_rules",
    },
    "Customer": {
        "after_insert": "helpdesk.integrations.erpnext.customer.after_insert",
        "on_update": "helpdesk.integrations.erpnext.customer.on_update",
        "before_rename": "helpdesk.integrations.erpnext.customer.before_rename",
        "after_rename": "helpdesk.integrations.erpnext.customer.after_rename",
        "on_trash": "helpdesk.integrations.erpnext.customer.on_trash",
    },
    "User Permission": {
        "before_validate": "helpdesk.integrations.erpnext.user_permission.before_validate",
        "after_insert": "helpdesk.integrations.erpnext.user_permission.after_insert",
        "on_update": "helpdesk.integrations.erpnext.user_permission.on_update",
        "on_trash": "helpdesk.integrations.erpnext.user_permission.on_trash",
    },
    "DocShare": {
        "before_validate": "helpdesk.integrations.erpnext.doc_share.before_validate",
        "after_insert": "helpdesk.integrations.erpnext.doc_share.after_insert",
        "on_update": "helpdesk.integrations.erpnext.doc_share.on_update",
        "on_trash": "helpdesk.integrations.erpnext.doc_share.on_trash",
    },
    "Notification Log": {
        "before_insert": "helpdesk.extends.notification_log.before_insert",
    },
    "ToDo": {
        "validate": [
            "helpdesk.ticket_reader.refuse_ticket_reader_activity",
            "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.check_ticket_assignment",
        ],
        "on_trash": "helpdesk.ticket_reader.refuse_ticket_reader_activity",
    },
    "Comment": {
        "validate": "helpdesk.ticket_reader.refuse_ticket_reader_activity",
        "on_trash": "helpdesk.ticket_reader.refuse_ticket_reader_activity",
    },
    "User": {
        "on_update": "helpdesk.extends.user.sync_agent_name",
        "after_rename": "helpdesk.extends.user.rename_agent",
    },
    "User Invitation": {
        "validate": "helpdesk.extends.user_invitation.keep_redirect_on_site",
    },
    "Tag": {
        "before_validate": "helpdesk.extends.labels.check_tag",
        "before_rename": "helpdesk.extends.labels.check_tag_rename",
    },
    "Tag Link": {
        "before_validate": "helpdesk.extends.labels.check_tag_link",
    },
    "Kanban Board": {
        "before_validate": "helpdesk.extends.labels.check_kanban_columns",
    },
    "Kanban Board Column": {
        "before_validate": "helpdesk.extends.labels.check_kanban_column",
    },
    "Property Setter": {
        "before_validate": "helpdesk.extends.labels.check_select_options",
    },
    "Custom Field": {
        "before_validate": "helpdesk.extends.labels.check_select_options",
    },
    "Dashboard Chart": {
        "before_insert": "helpdesk.extends.dashboard_widgets.check_widget_create",
    },
    "Number Card": {
        "before_insert": "helpdesk.extends.dashboard_widgets.check_widget_create",
    },
    "List Filter": {
        "before_validate": "helpdesk.extends.list_filter.check_list_filter",
        "before_rename": "helpdesk.extends.list_filter.check_list_filter",
        "on_trash": "helpdesk.extends.list_filter.check_list_filter",
    },
    "Workspace": {
        "before_validate": "helpdesk.extends.workspace.check_workspace_write",
        "before_rename": "helpdesk.extends.workspace.check_workspace_change",
        "on_trash": "helpdesk.extends.workspace.check_workspace_change",
    },
}

# For List View
permission_query_conditions = {
    "HD Notification": "helpdesk.helpdesk.doctype.hd_notification.hd_notification.permission_query",
    "HD Ticket": "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.permission_query",
    "HD Saved Reply": "helpdesk.helpdesk.doctype.hd_saved_reply.hd_saved_reply.permission_query",
    "HD Customer": "helpdesk.helpdesk.doctype.hd_customer.hd_customer.permission_query",
    "HD Article": "helpdesk.helpdesk.doctype.hd_article.hd_article.permission_query",
    "HD View": "helpdesk.helpdesk.doctype.hd_view.hd_view.permission_query",
}

has_permission = {
    "HD Notification": "helpdesk.helpdesk.doctype.hd_notification.hd_notification.has_permission",
    "HD Ticket Comment": "helpdesk.helpdesk.doctype.hd_ticket_comment.hd_ticket_comment.has_permission",
    "HD Agent": "helpdesk.helpdesk.doctype.hd_agent.hd_agent.has_permission",
    "HD Ticket": "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.has_permission",
    "HD Saved Reply": "helpdesk.helpdesk.doctype.hd_saved_reply.hd_saved_reply.has_permission",
    "HD Customer": "helpdesk.helpdesk.doctype.hd_customer.hd_customer.has_permission",
    "HD Article": "helpdesk.helpdesk.doctype.hd_article.hd_article.has_permission",
    "HD View": "helpdesk.helpdesk.doctype.hd_view.hd_view.has_permission",
    "File": "helpdesk.ticket_reader.ticket_reader_file_permission",
}


# DocType Class
# ---------------
# Override standard doctype classes
override_doctype_class = {
    "Email Account": "helpdesk.overrides.email_account.CustomEmailAccount",
    "Assignment Rule": "helpdesk.overrides.assignment_rule.HelpdeskAssignmentRule",
    "User Invitation": "helpdesk.overrides.user_invitation.HelpdeskUserInvitation",
    "File": "helpdesk.overrides.file.HelpdeskFile",
}

ignore_links_on_delete = [
    "HD Notification",
    "HD Ticket Comment",
]

# Requests
# ---------------
# Interim backport of frappe/frappe#44068 that also ignores a client's force,
# in Document.rename and frappe.rename_doc: drop with
# helpdesk/overrides/document.py.
# refuse_identity_changes runs for jobs too, as bulk edit applies client values
# in one (helpdesk/overrides/document_update.py).
before_request = [
    "helpdesk.overrides.document.ignore_client_validate_rename",
    "helpdesk.overrides.document_update.refuse_identity_changes",
    # Request-only: only a request carries a client's cmd to the comment methods.
    "helpdesk.overrides.comment_images.bound_comment_images",
]
before_job = ["helpdesk.overrides.document_update.refuse_identity_changes"]
override_whitelisted_methods = {
    "frappe.rename_doc": "helpdesk.overrides.document.rename_doc",
    # Both names: Frappe maps its legacy one to the api one, and an override is
    # looked up once, for the name a client asks for.
    "frappe.core.api.file.zip_files": "helpdesk.overrides.file.zip_files",
    "frappe.core.doctype.file.file.zip_files": "helpdesk.overrides.file.zip_files",
    "frappe.desk.doctype.workspace.workspace.duplicate_page": "helpdesk.overrides.workspace.duplicate_page",
}

# Ticket template options
# ---------------
# Dotted paths of whitelisted methods a ticket template field may name in
# URL/Method to load its options. Every viewer's browser calls the method, so
# list only reviewed, read-only option providers. Empty turns the feature off.
helpdesk_ticket_option_methods = []

# setup wizard
# setup_wizard_requires = "assets/helpdesk/js/setup_wizard.js"
# setup_wizard_stages = "helpdesk.setup.setup_wizard.get_setup_stages"
setup_wizard_complete = "helpdesk.setup.setup_wizard.setup_complete"


# Testing
# ---------------

before_tests = "helpdesk.test_utils.before_tests"
auth_hooks = ["helpdesk.auth.authenticate"]
