"""Configuration that is versioned and can be proposed by AI. Each section reads and writes plain JSON."""
from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import ValidationError


@dataclass(frozen=True)
class Section:
    key: str
    label: str
    read: Callable[[], dict]
    validate: Callable[[dict], list]  # -> list of Uzbek error texts
    apply: Callable[[dict], None]
    label_for: Callable[[list], str] = lambda path: " → ".join(str(p) for p in path)
    dry_run: Callable[[dict], list] | None = None  # -> list of texts about recently closed claims


_sections: dict[str, Section] = {}


def register(section: Section):
    _sections[section.key] = section


def get_section(key) -> Section:
    if key not in _sections:
        raise ValidationError(f"Bunday bo'lim yo'q: {key}. Bo'limlar: {', '.join(_sections)}")
    return _sections[key]


def sections():
    return list(_sections.values())


def merge_patch(target, patch):
    if not isinstance(patch, dict):
        return patch
    result = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


def make_patch(old: dict, new: dict) -> dict:
    patch = {k: None for k in old if k not in new}
    for key, value in new.items():
        if key not in old:
            patch[key] = value
        elif old[key] != value:
            both = isinstance(value, dict) and isinstance(old[key], dict)
            patch[key] = make_patch(old[key], value) if both else value
    return patch


def _show(value):
    if value is True:
        return "ha"
    if value is False:
        return "yo'q"
    if value in (None, ""):
        return "—"
    return str(value)


def diff_rows(section: Section, old, new, path=()):
    """[{label, old, new, kind}] for the review page."""
    rows = []
    for key in sorted(set(old) | set(new), key=str):
        here = [*path, key]
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            rows += diff_rows(section, a, b, here)
            continue
        kind = "added" if key not in old else "removed" if key not in new else "changed"
        if isinstance(a or b, dict):
            a, b = ("; ".join(f"{k}: {_show(v)}" for k, v in x.items()) if x else None for x in (a, b))
        rows.append({"label": section.label_for(here), "old": _show(a), "new": _show(b), "kind": kind})
    return rows
