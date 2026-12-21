from django.urls import NoReverseMatch, reverse

from .models import Role

A, S, K, C, F, V = (Role.ADMIN, Role.SPECIALIST, Role.SECRETARY, Role.COMMITTEE, Role.FINANCE, Role.VIEWER)
MENU = [
    ("Ish", [
        ("dashboard", "Bosh sahifa", (A, S, K, C, F, V)),
        ("intake:list", "Kiruvchi xatlar", (S,)),
        ("claims:list", "Da'volar", (S, K, C, F)),
        ("committee:queue", "Qo'mita navbati", (K, C)),
        ("finance:queue", "To'lovlar", (F,)),
        ("policies:list", "Polislar", (S, K, F)),
        ("finance:reports", "Hisobotlar", (S, K, F, V)),
        ("claims:pending", "AI takliflari", (S,)),
    ]),
    ("Boshqaruv", [
        ("configuration:index", "Sozlamalar", (A,)),
        ("accounts:users", "Foydalanuvchilar", (A,)),
        ("audit:list", "Audit jurnali", (A,)),
    ]),
]


def navigation(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    match = getattr(request, "resolver_match", None)
    current = match.view_name if match else ""
    menu = []
    for title, items in MENU:
        links = []
        for name, label, roles in items:
            if not user.has_role(*roles):
                continue
            try:
                url = reverse(name)
            except NoReverseMatch:
                continue
            app = name.split(":")[0]
            active = current == name or (":" in name and current.split(":")[0] == app and name in (
                "intake:list", "claims:list", "configuration:index", "policies:list") and current != "claims:pending")
            links.append({"url": url, "label": label, "active": active})
        if links:
            menu.append((title, links))
    from apps.events.models import Notification

    return {"menu": menu, "unread_count": Notification.objects.filter(user=user, read_at=None).count()}
