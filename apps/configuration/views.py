from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.tenants.context import require_tenant
from apps.tenants.models import Tenant

from . import services
from .forms import CompanyForm, SettingsForm
from .models import ConfigChange, ConfigVersion
from .schema import all_settings
from .sections import sections

admin_only = role_required(Role.ADMIN)

TILES = [
    ("Kompaniya", [
        ("company", "Kompaniya ma'lumotlari", "Yuridik nomi, yig'ilish manzili va shahar"),
        ("settings", "Umumiy sozlamalar", "Muddatlar, eslatmalar, bayonnoma raqami, AI maxfiyligi"),
        ("committee", "Sug'urta qo'mitasi", "Mahsulot bo'yicha a'zolar, rollar va tartib"),
    ]),
    ("Mahsulot va hujjatlar", [
        ("products", "Mahsulotlar", "Qoidalar bandlari va tasdiqlangan sanalar"),
        ("banks", "Banklar", "Naf oluvchi banklar va ularning pochta manzillari"),
        ("checklists", "Hujjatlar ro'yxati", "Har bir da'vo turi uchun kerakli hujjatlar"),
        ("rules", "Tekshiruvlar", "Avtomatik tekshiruv qoidalari va parametrlari"),
        ("templates", "Bayonnoma shablonlari", "Word shablonlar va ularning versiyalari"),
    ]),
    ("Aloqa kanallari", [
        ("mailboxes", "Pochta qutilari", "Bank xatlari keladigan IMAP qutilar"),
        ("bots", "Telegram bot", "BotFather tokeni va ulanishni sinash"),
        ("messages", "Xabar matnlari", "Bot yuboradigan matnlar"),
    ]),
    ("Nazorat", [
        ("changes", "O'zgarishlar tarixi", "Taklif qilingan va tasdiqlangan sozlamalar, versiyalar"),
        ("mcp:tokens", "API tokenlar", "O'z AI yordamchingizni ulash"),
    ]),
]


@admin_only
def index(request):
    groups = []
    for title, tiles in TILES:
        links = []
        for name, label, text in tiles:
            try:
                links.append((reverse(name if ":" in name else f"configuration:{name}"), label, text))
            except NoReverseMatch:
                continue
        if links:
            groups.append((title, links))
    waiting = ConfigChange.objects.filter(status=ConfigChange.Status.DRAFT).count()
    return render(request, "configuration/index.html", {"groups": groups, "waiting": waiting})


@admin_only
def company(request):
    form = CompanyForm(request.POST or None, instance=Tenant.objects.get(pk=require_tenant().pk))
    if request.method == "POST" and form.is_valid():
        services.save_company(form)
        messages.success(request, "Kompaniya ma'lumotlari saqlandi.")
        return redirect("configuration:index")
    return render(request, "configuration/simple_form.html", {"form": form, "title": "Kompaniya ma'lumotlari"})


@admin_only
def settings_view(request):
    form = SettingsForm(request.POST or None, initial=all_settings())
    if request.method == "POST" and form.is_valid():
        return save_section(request, "settings", form.cleaned_data) or render(
            request, "configuration/simple_form.html", {"form": form, "title": "Umumiy sozlamalar"})
    return render(request, "configuration/simple_form.html", {
        "form": form, "title": "Umumiy sozlamalar", "button": "Farqni ko'rish",
        "help": "Keyingi sahifada o'zgarishlarni ko'rib, tasdiqlaysiz."})


def save_section(request, key, data):
    """Turn a web form into a draft and open its review page. None when there was an error."""
    try:
        change = services.propose_new_state(key, data)
    except ValidationError as exc:
        for m in exc.messages:
            messages.error(request, m)
        return None
    return redirect("configuration:change", pk=change.pk)


@admin_only
def changes(request):
    labels = {s.key: s.label for s in sections()}
    history = list(ConfigChange.objects.select_related("created_by", "decided_by")[:100])
    versions = list(ConfigVersion.objects.select_related("change", "created_by").order_by("section", "-number")[:200])
    newest = {}
    for v in versions:
        newest.setdefault(v.section, v.pk)
        v.label, v.is_current = labels.get(v.section, v.section), newest[v.section] == v.pk
    for c in history:
        c.label = labels.get(c.section, c.section)
    return render(request, "configuration/changes.html", {"changes": history, "versions": versions})


@admin_only
def change(request, pk):
    obj = get_object_or_404(ConfigChange, pk=pk)
    ctx = {"change": obj}
    if obj.status == ConfigChange.Status.DRAFT:
        ctx.update(services.review(obj))
    return render(request, "configuration/change.html", ctx)


@admin_only
@require_POST
def decide(request, pk):
    get_object_or_404(ConfigChange, pk=pk)
    try:
        if request.POST.get("decision") == "approve":
            services.approve(pk, request.POST.get("fingerprint", ""))
            messages.success(request, "O'zgarish tasdiqlandi va kuchga kirdi.")
        else:
            services.reject(pk)
            messages.success(request, "Taklif rad etildi.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("configuration:change", pk=pk)
    return redirect("configuration:changes")


@admin_only
@require_POST
def rollback(request, pk):
    version = get_object_or_404(ConfigVersion, pk=pk)
    try:
        services.rollback(version)
        messages.success(request, f"{version.number}-versiya qayta tiklandi.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("configuration:changes")
