"""Settings pages for simple tables and for the versioned sections edited as forms."""
from django import forms
from django.forms import formset_factory
from django.shortcuts import render

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.checks.models import Severity
from apps.checks.rules import RULES
from apps.checks.services import config as rules_config
from apps.claims.models import ClaimType
from apps.core.forms import TenantForm
from apps.documents import checklists
from apps.intake.forms import MailboxForm
from apps.intake.models import Mailbox
from apps.policies.forms import BankForm, ProductForm
from apps.policies.models import Bank, Product
from apps.telegram_bot import texts
from apps.telegram_bot.forms import BotForm, MessagesForm
from apps.telegram_bot.models import TelegramBot

from .crud import Crud
from .views import save_section

admin_only = role_required(Role.ADMIN)


class BotCrud(Crud):
    def list_view(self, request):
        self_can_add = not TelegramBot.objects.exists()
        page = Crud(**{**self.__dict__, "can_add": self_can_add})
        return Crud.list_view(page, request)


CRUDS = [
    Crud("products", "Mahsulotlar", Product, ProductForm, [
        ("Nomi", "name"), ("Kod", "code"), ("Faol", "is_active")],
        help="Bandlar bayonnoma matnida ishlatiladi.", can_add=False),
    Crud("banks", "Banklar", Bank, BankForm, [("Nomi", "name"), ("Xat manzillari", "notice_emails")]),
    Crud("mailboxes", "Pochta qutilari", Mailbox, MailboxForm, [
        ("Nomi", "name"), ("Vazifasi", lambda b: b.get_purpose_display()), ("Login", "username"),
        ("Oxirgi tekshiruv", lambda b: b.last_polled_at.astimezone().strftime("%d.%m.%Y %H:%M")
            if b.last_polled_at else "—"),
        ("Xato", lambda b: b.last_error or "—"), ("Faol", "is_active")],
        help="Qutidagi xatlar faqat o'qiladi: hech narsa o'chirilmaydi va o'qilgan deb belgilanmaydi.",
        actions=[("intake:test_mailbox", "Ulanishni tekshirish")]),
    BotCrud("bots", "Telegram bot", TelegramBot, BotForm, [
        ("Bot", str), ("Faol", "is_active"), ("Xato", lambda b: b.last_error or "—")],
        help="Telegramda @BotFather orqali bot oching va u bergan tokenni shu yerga kiriting. Saqlagach, "
             "«Botni tekshirish» tugmasini bosing.",
        actions=[("telegram:test", "Botni tekshirish")]),
]


# --- checklists -----------------------------------------------------------------------------------------------
class ChecklistRow(TenantForm):
    doc_type = forms.CharField(label="Kod", max_length=49)
    label = forms.CharField(label="Nomi", max_length=200)
    help = forms.CharField(label="Bot uchun izoh", max_length=500, required=False)
    required = forms.BooleanField(label="Majburiy", required=False)
    from_relative = forms.BooleanField(label="Botda", required=False)
    order = forms.IntegerField(label="Tartib", min_value=0, max_value=999, initial=99)


ChecklistFormSet = formset_factory(ChecklistRow, extra=2, can_delete=True)


@admin_only
def checklists_page(request):
    data = checklists.read()
    sets = []
    for t in ClaimType:
        rows = [{"doc_type": k, **v} for k, v in data[t.value].items()]
        rows.sort(key=lambda r: r["order"])
        sets.append((t, ChecklistFormSet(request.POST or None, initial=rows, prefix=t.value)))
    if request.method == "POST" and all([s.is_valid() for _, s in sets]):
        new = {}
        for t, formset in sets:
            new[t.value] = {}
            for f in formset.forms:
                d = dict(f.cleaned_data)
                if d and d.get("doc_type") and not d.pop("DELETE", False):
                    new[t.value][d.pop("doc_type")] = d
        done = save_section(request, "checklists", new)
        if done:
            return done
    return render(request, "configuration/checklists.html", {"sets": sets})


# --- rules ----------------------------------------------------------------------------------------------------
@admin_only
def rules_page(request):
    current = rules_config()
    if request.method == "POST":
        new, p = {}, request.POST
        for code, rule in RULES.items():
            params = {}
            for key, default in rule.params.items():
                raw = p.get(f"{code}.{key}", "")
                if isinstance(default, list):
                    params[key] = [x.strip() for x in raw.splitlines() if x.strip()]
                else:
                    params[key] = int(raw) if raw.strip().isdigit() else raw
            new[code] = {"enabled": f"{code}.enabled" in p, "severity": p.get(f"{code}.severity"), "params": params}
        done = save_section(request, "rules", new)
        if done:
            return done
        current = new
    rows = [{"rule": r, "config": current[c], "params": [
        (k, r.param_labels[k], "\n".join(v) if isinstance(v, list) else v, isinstance(v, list))
        for k, v in current[c]["params"].items()]} for c, r in RULES.items()]
    return render(request, "configuration/rules.html", {"rows": rows, "severities": Severity.choices})


@admin_only
def messages_page(request):
    form = MessagesForm(request.POST or None, initial=texts.read())
    if request.method == "POST" and form.is_valid():
        done = save_section(request, "messages", {
            k: v.replace("\r\n", "\n") for k, v in form.cleaned_data.items()})
        if done:
            return done
    return render(request, "configuration/simple_form.html", {
        "form": form, "title": "Xabar matnlari", "button": "Farqni ko'rish",
        "help": "Telegram bot yuboradigan matnlar. Keyingi sahifada o'zgarishlarni ko'rib, tasdiqlaysiz."})
