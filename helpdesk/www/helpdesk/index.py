import hashlib
import re

import frappe
from frappe import _
from frappe.integrations.frappe_providers.frappecloud_billing import is_fc_site
from frappe.utils import cint, get_system_timezone
from frappe.utils.change_log import get_source_url
from frappe.utils.jinja_globals import is_rtl
from frappe.utils.telemetry import capture

from helpdesk.utils import get_agent_name

no_cache = 1


def get_context(context):
    frappe.db.commit()
    context.boot = get_boot()

    # telemetry
    if frappe.session.user != "Guest":
        capture("active_site", "helpdesk")
    return context


@frappe.whitelist(methods=["POST"], allow_guest=True)
def get_context_for_dev():
    if not frappe.conf.developer_mode:
        frappe.throw(_("This method is only meant for developer mode"))
    return get_boot()


def get_boot():
    return frappe._dict(
        {
            "default_route": get_default_route(),
            "site_name": frappe.local.site,
            "read_only_mode": frappe.flags.read_only,
            "csrf_token": frappe.sessions.get_csrf_token(),
            "setup_complete": cint(frappe.get_system_settings("setup_complete")),
            "is_fc_site": is_fc_site(),
            "session_user": frappe.session.user,
            "agent": get_agent_name(),
            "date_format": frappe.get_system_settings("date_format"),
            "time_format": frappe.get_system_settings("time_format"),
            "default_country": frappe.db.get_default("country"),
            "timezone": {
                "system": get_system_timezone(),
                "user": frappe.db.get_value("User", frappe.session.user, "time_zone")
                or get_system_timezone(),
            },
            "lang": frappe.local.lang,
            "dir": "rtl" if is_rtl() else "ltr",
            "apps": frappe.get_installed_apps(),
            "telemetry": get_telemetry_boot(),
            "sidebar_links": get_sidebar_links(),
            **get_site_boot(),
        }
    )


def get_site_boot():
    """Site branding and sign-in settings, rendered into index.html so the tab
    shows the site's name and icon before the app loads (None keeps the
    upstream defaults)."""
    return {
        "brand_name": frappe.db.get_single_value("HD Settings", "brand_name"),
        # Same precedence as helpdesk.api.config.get_config, minus its default.
        "favicon": frappe.db.get_single_value("HD Settings", "favicon")
        or frappe.db.get_single_value("Website Settings", "favicon"),
        "disable_user_pass_login": cint(
            frappe.get_system_settings("disable_user_pass_login")
        ),
        "source_url": get_source_url("helpdesk"),
    }


SIDEBAR_LINKS_CONF_KEY = "helpdesk_sidebar_links"
SIDEBAR_LINKS_ERROR_TITLE = "Helpdesk sidebar links"
SIDEBAR_LINKS_CACHE_PREFIX = "helpdesk:sidebar_links:error:"
SIDEBAR_LINKS_MAX = 10
SIDEBAR_LINK_LABEL_MAX = 40
SIDEBAR_LINK_DEFAULT_ICON = "link"
SIDEBAR_LINK_ICON = re.compile(r"[a-z0-9-]+")
SIDEBAR_LINK_ROUTE = re.compile(r"/app/[a-z0-9-]+")


def get_sidebar_links():
    """Agent-sidebar links to Desk list views, from the `helpdesk_sidebar_links`
    site config: a list of {"label", "doctype", "icon"?}. Each link is shown
    only to System Users who can read its DocType.

    The page must always render: an invalid entry is skipped and any error
    returns no links. Both are written to the Error Log at most once an hour
    each, so a bad config doesn't write on every page load.
    """
    try:
        entries = frappe.conf.get(SIDEBAR_LINKS_CONF_KEY)
        if not entries or frappe.session.user == "Guest":
            return []
        if (
            frappe.get_cached_value("User", frappe.session.user, "user_type")
            != "System User"
        ):
            return []
        if not isinstance(entries, list):
            _log_sidebar_link_error("the value is not a list")
            return []
        if len(entries) > SIDEBAR_LINKS_MAX:
            # Keep the first ones rather than hiding every link over one extra.
            _log_sidebar_link_error(
                f"more than {SIDEBAR_LINKS_MAX} entries; only the first "
                f"{SIDEBAR_LINKS_MAX} are used"
            )
            entries = entries[:SIDEBAR_LINKS_MAX]

        links = []
        for index, entry in enumerate(entries):
            link = _parse_sidebar_link(index, entry)
            if link and frappe.has_permission(link.pop("doctype"), "read"):
                links.append(link)
        return links
    except Exception as exc:
        _log_sidebar_link_error(
            frappe.get_traceback(),
            key=f"{type(exc).__module__}.{type(exc).__qualname__}:{exc}",
        )
        return []


def _parse_sidebar_link(index, entry):
    """A {label, route, icon, doctype} dict for a valid entry, else None after
    logging why. The route is derived from the DocType, never taken from config.
    """
    reason = None
    if not isinstance(entry, dict):
        reason = "the entry is not an object"
    else:
        label, doctype = entry.get("label"), entry.get("doctype")
        icon = entry.get("icon")
        if not isinstance(label, str) or not label.strip():
            reason = "label must be a non-empty string"
        elif len(label.strip()) > SIDEBAR_LINK_LABEL_MAX:
            reason = f"label is longer than {SIDEBAR_LINK_LABEL_MAX} characters"
        elif icon is not None and not (
            isinstance(icon, str) and SIDEBAR_LINK_ICON.fullmatch(icon)
        ):
            reason = "icon must contain only a-z, 0-9 and -"
        elif not isinstance(doctype, str) or not frappe.db.exists("DocType", doctype):
            reason = "doctype is not an existing DocType"
        else:
            route = "/app/" + frappe.scrub(doctype).replace("_", "-")
            if not SIDEBAR_LINK_ROUTE.fullmatch(route):
                reason = "doctype has no plain /app/ route"
            else:
                return {
                    "label": label.strip(),
                    "route": route,
                    "icon": icon or SIDEBAR_LINK_DEFAULT_ICON,
                    "doctype": doctype,
                }
    _log_sidebar_link_error(f"entry {index}: {reason}")
    return None


def _log_sidebar_link_error(message, key=None):
    """Write `message` to the Error Log unless the same error was logged in the
    last hour. Messages name the entry index and the reason, never user data.
    """
    digest = hashlib.sha256((key or message).encode()).hexdigest()[:16]
    # Never raises: logging must not break the page. Without the cache there
    # is no rate limit, so nothing is written.
    try:
        cache = frappe.cache()
        key = cache.make_key(SIDEBAR_LINKS_CACHE_PREFIX + digest)
        if cache.set(key, 1, ex=3600, nx=True):
            frappe.log_error(
                title=SIDEBAR_LINKS_ERROR_TITLE,
                message=f"{SIDEBAR_LINKS_CONF_KEY}: {message}",
            )
    except Exception:
        pass


def get_default_route():
    return "/helpdesk"


def get_telemetry_boot():
    """Direct-mode config for the browser telemetry client, as a boot value.

    Telemetry must never break the page: older frappe versions have no pulse
    module, and any boot_config error degrades to "disabled". The key it
    ships is a public write-only ingest key (same as desk boot).
    """
    try:
        from frappe.utils.telemetry.pulse.client import boot_config

        return boot_config()
    except Exception:
        return {"enabled": False}
