import json

import frappe

ALLOWED_PATHS = [
    "/api/method/ping",
    "/api/method/login",
    "/api/method/logout",
    "/api/method/frappe.core.doctype.user.user.sign_up",
    "/api/method/frappe.core.doctype.user.user.verify_password",
    "/api/method/frappe.core.doctype.user.user.test_password_strength",
    "/api/method/frappe.core.doctype.communication.email.mark_email_as_seen",
    "/api/method/frappe.realtime.get_user_info",
    "/api/method/frappe.realtime.can_subscribe_doc",
    "/api/method/frappe.realtime.can_subscribe_doctype",
    "/api/method/frappe.realtime.has_permission",
    "/api/method/frappe.integrations.oauth2.authorize",
    "/api/method/frappe.integrations.oauth2.approve",
    "/api/method/frappe.integrations.oauth2.get_token",
    "/api/method/frappe.www.login.login_via_google",
    "/api/method/frappe.www.login.login_via_github",
    "/api/method/frappe.www.login.login_via_facebook",
    "/api/method/frappe.www.login.login_via_frappe",
    "/api/method/frappe.www.login.login_via_office365",
    "/api/method/frappe.www.login.login_via_salesforce",
    "/api/method/frappe.www.login.login_via_fairlogin",
    "/api/method/frappe.www.login.login_via_keycloak",
    "/api/method/frappe.www.login.send_login_link",
    "/api/method/frappe.www.login.login_via_token",
    "/api/method/frappe.www.login.login_via_key",
    "/api/method/frappe.www.login.custom",
    "/api/method/frappe.integrations.oauth2_logins.login_via_frappe",
    "/api/method/frappe.integrations.oauth2_logins.login_via_office365",
    "/api/method/frappe.integrations.oauth2_logins.login_via_salesforce",
    "/api/method/frappe.integrations.oauth2_logins.login_via_fairlogin",
    "/api/method/frappe.core.api.user_invitation.get_pending_invitations",
    "api/method/frappe.core.api.user_invitation.get_pending_invitations",
    "/api/method/frappe.integrations.oauth2.openid_profile",
    "/api/method/frappe.website.doctype.web_page_view.web_page_view.make_view_log",
    "/api/method/upload_file",
    "/api/method/frappe.search.web_search",
    "/api/method/frappe.email.queue.unsubscribe",
    "/api/method/frappe.website.doctype.web_form.web_form.accept",
    "/api/method/frappe.core.doctype.user.user.test_password_strength",
    "/api/method/frappe.core.doctype.user.user.update_password",
    "/api/method/frappe.utils.telemetry.pulse.client.is_enabled",
    "/api/method/frappe.client.get_value",
    "/api/method/frappe.client.get_count",
    "/api/method/frappe.client.get",
    "/api/method/frappe.client.insert",
    "/api/method/frappe.client.set_value",
    "/api/method/frappe.client.delete",
    "/api/method/frappe.client.get_list",
    "/api/method/frappe.client.rename_doc",
    "/api/method/frappe.onboarding.get_onboarding_status",
    "/api/method/frappe.utils.print_format.download_pdf",
    "/api/method/frappe.desk.search.search_link",
    "/api/method/frappe.core.doctype.user.user.reset_password",
    "/api/method/frappe.desk.form.load.getdoctype",
    "/api/method/run_doc_method",
    "/api/method/frappe.core.api.user_invitation.accept_invitation",
    "/api/method/frappe.core.api.user_invitation.cancel_invitation",
    "/api/method/frappe.core.api.user_invitation.invite_by_email",
    "/api/method/frappe.desk.reportview.export_query",
]

WILDCARD_PATHS = [
    "/api/method/frappe.integrations.oauth2_logins.custom",
]

OWN_APPS = ("helpdesk", "telephony")


def authenticate():
    if not frappe.conf.get("block_endpoints"):
        return

    if frappe.form_dict.cmd:
        path = f"/api/method/{frappe.form_dict.cmd}"
    else:
        path = frappe.request.path
    user_type = frappe.db.get_value("User", frappe.session.user, "user_type")

    if user_type == "System User":
        return

    if path == "/api/method/run_doc_method" and frappe.form_dict.get("docs"):
        # run_doc_method builds the document from `docs` and checks permission on that
        # copy, so a caller could name any record. Portal pages call it by dt/dn only.
        frappe.throw(
            "Run a document method by doctype and name (dt, dn), not a client-built document",
            frappe.PermissionError,
        )

    if not path.startswith("/api/"):
        return

    if _is_own_app_call():
        return

    for p in WILDCARD_PATHS:
        if path.startswith(p):
            return

    if is_server_script_path(path):
        return

    if is_custom_app_endpoint(path):
        return

    if path in ALLOWED_PATHS:
        return
    frappe.throw(f"Access not allowed for this URL: {path}", frappe.PermissionError)


def _url_method(path: str) -> str:
    """The method Frappe runs for an /api/method/ URL, as its v1 API reads it."""
    if not path.startswith("/api/method/"):
        return ""
    return path[len("/api/method/") :].split("/")[0]


def _is_own_app_call() -> bool:
    """Whether every method the request names is defined in OWN_APPS. Frappe v15
    runs `cmd` ahead of the URL and later versions route /api/ URLs first, so a
    `cmd` and an /api/ URL must both pass."""
    url = getattr(getattr(frappe.local, "request", None), "path", "") or ""
    methods = [frappe.form_dict.cmd] if frappe.form_dict.cmd else []
    if url.startswith("/api/"):
        methods.append(_url_method(url))
    return bool(methods) and all(_is_own_app_method(m) for m in methods)


def _is_own_app_method(cmd) -> bool:
    """Whether `cmd` runs a function defined in one of OWN_APPS. Frappe runs
    whatever a dotted path names, so a module's imports are reachable too."""
    if not isinstance(cmd, str) or cmd.split(".", 1)[0] not in OWN_APPS:
        return False
    try:
        cmd = frappe.override_whitelisted_method(cmd)
        if cmd.split(".", 1)[0] not in frappe.get_installed_apps():
            return False
        module = frappe.get_attr(cmd).__module__ or ""
        return module.split(".", 1)[0] in OWN_APPS
    except Exception:
        return False


def is_server_script_path(path):
    endpoint = path.split("/api/method/")[-1]
    if frappe.db.exists(
        "Server Script", {"script_type": "API", "api_method": endpoint, "disabled": 0}
    ):
        return True
    return False


def is_custom_app_endpoint(path):
    allowed_custom_endpoints = frappe.conf.get("allowed_custom_endpoints", [])

    if isinstance(allowed_custom_endpoints, str):
        try:
            parsed = json.loads(allowed_custom_endpoints)
            allowed_custom_endpoints = (
                parsed if isinstance(parsed, list) else [allowed_custom_endpoints]
            )
        except Exception:
            allowed_custom_endpoints = [allowed_custom_endpoints]

    for endpoint in allowed_custom_endpoints:  # noqa: SIM110
        if endpoint in path:
            return True
    return False
