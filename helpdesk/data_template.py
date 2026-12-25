"""Render templates that settings hold, such as mail contents, the Reply-To
address, the outside-hours banner and assignment descriptions, with the data
they are given and nothing else.

`frappe.render_template` gives a template Frappe's server-script globals
(`frappe.get_doc`, `frappe.db.sql`, `frappe.sendmail` and the like), so
whoever writes one can read or change any record. Managers write these
templates, so they render here instead: in a sandbox with no loader, no
Frappe globals and a context of plain values, plus a few read-only helpers
under `frappe.utils`.
"""

import datetime
import decimal
import hashlib
from types import MappingProxyType

import frappe
from frappe.utils import (
    add_days,
    cint,
    cstr,
    escape_html,
    flt,
    fmt_money,
    format_datetime,
    format_time,
    formatdate,
    get_datetime,
    get_url,
    getdate,
    global_date_format,
    markdown,
    now,
    nowdate,
    sha256_hash,
    strip_html,
)
from frappe.utils.safe_exec import UNSAFE_ATTRIBUTES
from frappe.website.utils import abs_url

# Values a template may see as they are. They are immutable and their
# methods only compute; anything else reaches a template as text.
PLAIN_TYPES = frozenset(
    {
        str,
        int,
        float,
        bool,
        type(None),
        decimal.Decimal,
        datetime.date,
        datetime.datetime,
        datetime.time,
        datetime.timedelta,
    }
)

# Read-only helpers under `frappe.utils`: they compute, or read
# configuration and defaults. Not Frappe's SAFE_DATA_UTILS, which reads files.
UTILS = MappingProxyType(
    {
        "sha256_hash": sha256_hash,
        "get_url": get_url,
        "formatdate": formatdate,
        "format_datetime": format_datetime,
        "format_time": format_time,
        "global_date_format": global_date_format,
        "getdate": getdate,
        "get_datetime": get_datetime,
        "nowdate": nowdate,
        "now": now,
        "add_days": add_days,
        "cint": cint,
        "flt": flt,
        "cstr": cstr,
        "fmt_money": fmt_money,
        "escape_html": escape_html,
        "strip_html": strip_html,
    }
)

# Frappe's own filters and its jinja hook filters, listed so no hook adds one
FILTERS = {
    "json": frappe.as_json,
    "len": len,
    "int": cint,
    "str": cstr,
    "flt": flt,
    "global_date_format": global_date_format,
    "markdown": markdown,
    "abs_url": abs_url,
}

# Bounds on one `*` or `**` result, which a short template could otherwise make
# large enough to exhaust memory or CPU (`{{ 'x' * 10**11 }}`); a template's
# whole output is not bounded. A `*` result's size is its characters, or its
# items with each nested string, list or tuple counting its length.
MAX_REPEAT_LENGTH = 100_000  # as range's cap
SEQUENCE_TYPES = (str, bytes, list, tuple)
MAX_INT_BITS = 4096  # bits in an integer product or power

_environment = None


def translate(message, context=None):
    """Frappe's `_` without its `lang` argument, which Frappe reads as part of
    a file path."""
    return frappe._(cstr(message), context=None if context is None else cstr(context))


def repeat_unit_size(sequence) -> int:
    """The size of one copy of `sequence` in a `*`, as MAX_REPEAT_LENGTH counts
    it: a nested string, list or tuple, one level down, counts its length (an
    empty one still counts 1, as it is still an item)."""
    if isinstance(sequence, (str, bytes)):
        return len(sequence)
    return sum(max(len(i), 1) if isinstance(i, SEQUENCE_TYPES) else 1 for i in sequence)


def check_binop(operator: str, left, right) -> None:
    """Refuse a `*` or `**` whose result would exceed MAX_REPEAT_LENGTH or
    MAX_INT_BITS bits, before Python builds it."""
    from jinja2.exceptions import SecurityError

    if operator == "*":
        for sequence, count in ((left, right), (right, left)):
            if isinstance(sequence, SEQUENCE_TYPES) and isinstance(count, int):
                if repeat_unit_size(sequence) * max(count, 0) > MAX_REPEAT_LENGTH:
                    raise SecurityError("repeated sequence is too long")
                return
        if isinstance(left, int) and isinstance(right, int):
            if left.bit_length() + right.bit_length() > MAX_INT_BITS:
                raise SecurityError("integer product is too large")
    elif operator == "**":
        if isinstance(left, int) and isinstance(right, int) and abs(left) > 1:
            if right * left.bit_length() > MAX_INT_BITS:
                raise SecurityError("integer power is too large")


def get_environment():
    global _environment
    if _environment is None:
        from jinja2 import DebugUndefined
        from jinja2.sandbox import ImmutableSandboxedEnvironment

        unsafe = UNSAFE_ATTRIBUTES - {"format", "format_map"}

        class DataEnvironment(ImmutableSandboxedEnvironment):
            # Intercepted operators are also never folded at compile time.
            intercepted_binops = frozenset({"*", "**"})

            def is_safe_attribute(self, obj, attr, value):
                if attr in unsafe:
                    return False
                return super().is_safe_attribute(obj, attr, value)

            def call_binop(self, context, operator, left, right):
                check_binop(operator, left, right)
                return super().call_binop(context, operator, left, right)

        # No loader: include, import and extends fail. DebugUndefined and no
        # autoescape match Frappe's environment, so output stays the same.
        env = DataEnvironment(undefined=DebugUndefined)
        env.globals.pop("lipsum", None)
        env.filters.update(FILTERS)
        _environment = env
    return _environment


def plain_data(value):
    """A copy of `value` holding only PLAIN_TYPES, lists and `frappe._dict`s
    (so a missing field reads as None, as in Frappe's templates): a document,
    an object with methods or a callable becomes its text."""
    if type(value) in PLAIN_TYPES:
        return value
    if isinstance(value, dict):
        return frappe._dict({cstr(k): plain_data(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return [plain_data(v) for v in value]
    return cstr(value)


def _render(template: str, context: dict) -> str:
    values = plain_data(dict(context))
    values["frappe"] = MappingProxyType({"utils": UTILS})
    values["_"] = translate
    return get_environment().from_string(template).render(values)


def render_data_template(
    template: str | None,
    context: dict,
    *,
    title: str,
    default: str = "",
    reference_doctype: str | None = None,
    reference_name: str | None = None,
    log_interval: int | None = None,
):
    """Render `template` with a plain copy of `context` and `frappe.utils`
    (UTILS) only. An empty template renders "".

    A bare unknown `{{ name }}` renders as written and a missing field of a
    dict as None; calling or reading an attribute of anything else is an error.
    On any error the template is not shown to anyone: it is logged under
    `title` for System Managers, and the `default` template is rendered with
    the same context instead ("" if that fails too). With `log_interval`, the
    same title and template are logged at most once per that many seconds.
    """
    if not template:
        return ""

    mute_messages = frappe.flags.mute_messages
    frappe.flags.mute_messages = True
    try:
        return _render(template, context)
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        # the transaction is lost; let the caller retry the whole request
        raise
    except Exception:
        if _should_log(title, template, log_interval):
            # No frame variables: the context holds the document's fields.
            frappe.log_error(
                title=title,
                message=frappe.get_traceback(),
                reference_doctype=reference_doctype,
                reference_name=reference_name,
            )
    finally:
        frappe.flags.mute_messages = mute_messages

    if not default or default == template:
        return ""
    return render_data_template(
        default,
        context,
        title=title,
        reference_doctype=reference_doctype,
        reference_name=reference_name,
        log_interval=log_interval,
    )


def _should_log(title: str, template: str, log_interval: int | None) -> bool:
    """Whether to log a failure of `template` now: always without an interval,
    else only the first time in `log_interval` seconds (or if the cache is
    unavailable)."""
    if not log_interval:
        return True
    digest = hashlib.sha256(f"{title}\0{template}".encode()).hexdigest()
    key = frappe.cache.make_key(f"helpdesk:data_template_error:{digest}")
    try:
        return bool(frappe.cache.set(key, 1, ex=log_interval, nx=True))
    except Exception:
        return True


def template_error(template: str, context: dict) -> str | None:
    """Why `template` would fall back when rendered with `context`, or None if
    it renders. Nothing is logged or shown."""
    mute_messages = frappe.flags.mute_messages
    frappe.flags.mute_messages = True
    try:
        _render(template, context)
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        raise
    except Exception as e:
        return f"{type(e).__name__}: {e}"
    finally:
        frappe.flags.mute_messages = mute_messages
    return None
