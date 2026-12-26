import hashlib
import re

import frappe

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
            # The type, not the message: a per-request message would dodge the limit.
            dedupe=f"{type(exc).__module__}.{type(exc).__qualname__}",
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
        elif (
            not isinstance(doctype, str) or (meta := _get_doctype_meta(doctype)) is None
        ):
            reason = "doctype is not an existing DocType"
        elif meta.istable:
            reason = "doctype is a child table, which has no list view"
        else:
            # The canonical name, whatever the config's casing: get_meta caches under it.
            doctype = meta.name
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


def _get_doctype_meta(doctype):
    """The DocType's meta, or None if there is no such DocType."""
    messages = len(frappe.local.message_log)
    try:
        return frappe.get_meta(doctype)
    except frappe.DoesNotExistError:
        # get_meta queues a "not found" message for the response; drop it.
        del frappe.local.message_log[messages:]
        return None


def _log_sidebar_link_error(message, dedupe=None):
    """Write `message` to the Error Log unless the same error was logged in the
    last hour. A message names the entry index and the reason, never the entry's
    values; only an unexpected error logs its traceback.
    """
    digest = hashlib.sha256((dedupe or message).encode()).hexdigest()[:16]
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
