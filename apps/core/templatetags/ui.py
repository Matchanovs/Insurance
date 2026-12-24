from django import template

from apps.core.crypto import mask
from apps.core.parsing import format_money

register = template.Library()
register.filter("money", lambda v: format_money(v) if v not in (None, "") else "—")
register.filter("masked", mask)


@register.filter
def get(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.inclusion_tag("_form.html")
def form_fields(form, columns=1):
    return {"form": form, "columns": columns, "col": 12 // int(columns)}


@register.simple_tag(takes_context=True)
def query(context, **changes):
    """Current query string with some values replaced (paging keeps the filters)."""
    params = context["request"].GET.copy()
    for key, value in changes.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return "?" + params.urlencode()
