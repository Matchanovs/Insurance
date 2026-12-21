"""The conversation with a relative. Plain functions: an incoming message in, replies out. No network here."""
import re
from dataclasses import dataclass, field

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.claims.models import Claim, ClaimType, Party
from apps.documents import services as documents
from apps.events.services import emit
from apps.tenants.context import require_tenant

from . import texts
from .models import BotSession, LinkToken
from .services import digest

State = BotSession.State
PER_MINUTE, FILES_PER_HOUR = 30, 60
CODE = re.compile(r"K-\d{4}-\d{4,6}", re.I)
MARK = {"accepted": "✅", "pending": "☑️", "rejected": "❌", "missing": "⏳"}


@dataclass
class Incoming:
    chat_id: int
    user_id: int
    text: str = ""
    button: str = ""  # data of a pressed inline button
    contact_phone: str = ""
    contact_user_id: int | None = None
    file: bytes | None = None
    file_name: str = ""
    file_error: str = ""  # why the file could not be downloaded
    album: str = ""


@dataclass
class Reply:
    text: str
    buttons: list = field(default_factory=list)  # [(text, data)], one per row
    ask_contact: bool = False
    remove_keyboard: bool = False


def _limited(key, limit, seconds):
    key = f"tg:{require_tenant().pk}:{key}"
    cache.add(key, 0, seconds)
    try:
        return cache.incr(key) > limit
    except ValueError:
        return False


@transaction.atomic
def handle(m: Incoming) -> list[Reply]:
    if _limited(f"m:{m.chat_id}", PER_MINUTE, 60):
        first = cache.add(f"tg:{require_tenant().pk}:warn:{m.chat_id}", 1, 60)
        return [Reply("Juda ko'p xabar yuborildi. Bir daqiqadan keyin davom eting.")] if first else []
    BotSession.objects.get_or_create(chat_id=m.chat_id)
    session = BotSession.objects.select_for_update(of=("self",)).select_related("claim__applicant").get(
        chat_id=m.chat_id)
    text = m.text.strip()
    if text.startswith("/start"):
        return _start(session, m, text.partition(" ")[2].strip())
    if m.contact_phone:
        return _contact(session, m)
    if m.file is not None or m.file_error:
        return _file(session, m)
    if m.button and session.state in (State.READY, State.UPLOAD):
        return _button(session, m.button)
    code = CODE.search(text)
    if code and session.state in (State.NEW, State.PHONE):
        return _by_code(session, m, code.group(0).upper())
    if session.state in (State.READY, State.UPLOAD):
        return _checklist(session)
    if session.state == State.PHONE:
        return [Reply("Davom etish uchun pastdagi tugma orqali telefon raqamingizni yuboring.", ask_contact=True)]
    return [_welcome()]


def _welcome():
    return Reply(f"Assalomu alaykum! Bu {require_tenant().name} boti.\n\nMutaxassis yuborgan havolani oching yoki "
                 "murojaat kodingizni yozing (masalan: K-2026-0142).")


def _start(session, m, token):
    if not token:
        if session.claim_id and session.state != State.PHONE:
            return _checklist(session)
        return [_welcome()]
    link = LinkToken.objects.select_for_update().filter(token_hash=digest(token)).first()
    if link is None or link.expires_at < timezone.now() or link.used_by_chat not in (None, m.chat_id):
        return [Reply("Bu havola eskirgan yoki ishlatilgan. Mutaxassisdan yangi havola so'rang.")]
    link.used_by_chat = m.chat_id
    link.save()
    if link.user_id:
        from apps.accounts.models import User

        User.objects.filter(tenant=require_tenant(), pk=link.user_id).update(telegram_chat_id=m.chat_id)
        record("telegram.staff_linked", link.user)
        return [Reply("Tayyor! Endi ish bildirishnomalari shu yerga keladi.")]
    same = session.claim_id == link.claim_id and session.state in (State.READY, State.UPLOAD)
    if same:
        return _checklist(session)
    session.claim, session.by_link = link.claim, True
    return _ask_phone(session)


def _by_code(session, m, code):
    if _limited(f"code:{m.chat_id}", 5, 3600):
        return [Reply("Juda ko'p urinish. Bir soatdan keyin qayta urinib ko'ring yoki mutaxassisga qo'ng'iroq qiling.")]
    # the same answer for a wrong code, so codes cannot be guessed; the phone check comes next
    session.claim, session.by_link = Claim.objects.filter(code=code).first(), False
    session.state = State.PHONE
    session.save()
    return [Reply(f"{code}: davom etish uchun pastdagi tugma orqali telefon raqamingizni yuboring.", ask_contact=True)]


def _ask_phone(session):
    session.state, session.doc_type = State.PHONE, ""
    session.save()
    code = "greeting_disability" if session.claim.claim_type == ClaimType.DISABILITY else "greeting"
    return [Reply(texts.render(code, company=require_tenant().name, claim_code=session.claim.code), ask_contact=True)]


def _digits(phone):
    return re.sub(r"\D", "", phone)[-9:]


def _contact(session, m):
    if session.state != State.PHONE:
        return _checklist(session) if session.claim_id else [_welcome()]
    if m.contact_user_id != m.user_id:
        return [Reply("Iltimos, o'zingizning raqamingizni tugma orqali yuboring.", ask_contact=True)]
    claim, phone = session.claim, "+" + re.sub(r"\D", "", m.contact_phone)
    known = [_digits(p) for p in (claim.applicant.phones if claim and claim.applicant else "").split(",")]
    matches = _digits(phone) in [k for k in known if len(k) == 9]
    if claim is None or not (session.by_link or matches):
        session.claim, session.state = None, State.NEW
        session.save()
        return [Reply("Bu kod va telefon raqami bo'yicha murojaat topilmadi. Mutaxassisdan havola so'rang.",
                      remove_keyboard=True)]
    applicant = claim.applicant or Party(full_name="Ariza beruvchi")
    if not matches:
        applicant.phones = ", ".join(x for x in (applicant.phones, phone) if x)[:200]
    applicant.telegram_chat_id = m.chat_id
    applicant.save()
    if claim.applicant_id is None:
        claim.applicant = applicant
        claim.save(update_fields=["applicant", "updated_at"])
    session.state = State.READY
    session.save()
    record("telegram.connected", claim, after={"new_phone": not matches})
    return [Reply("Rahmat, raqamingiz qabul qilindi.", remove_keyboard=True), *_checklist(session)]


def _checklist(session):
    session.state, session.doc_type = State.READY, ""
    session.save()
    claim = session.claim
    if claim is None:
        return [_welcome()]
    if not claim.editable:
        return [Reply(f"{claim.code}: hujjatlar ko'rib chiqishga yuborilgan. Natijani shu yerda xabar qilamiz.")]
    rows = [r for r in documents.checklist(claim) if r["item"].from_relative]
    lines = []
    for r in rows:
        optional = "" if r["item"].required else " (ixtiyoriy)"
        lines.append(f"{MARK[r['status']]} {r['item'].label}{optional}")
    lines.append("\n✅ tekshirildi  ☑️ keldi  ⏳ kutilmoqda" + ("  ❌ qayta yuboring" if any(
        r["status"] == "rejected" for r in rows) else ""))
    text = texts.render("docs_request", company=require_tenant().name, claim_code=claim.code,
                        checklist="\n".join(lines))
    buttons = [(f"{MARK[r['status']]} {r['item'].label}", f"doc:{r['item'].doc_type}") for r in rows
               if r["status"] != "accepted"]
    return [Reply(text, buttons=buttons)]


def _button(session, data):
    if data == "list":
        return _checklist(session)
    if session.claim is None or not session.claim.editable:
        return _checklist(session)
    item = next((i for i in documents.checklist_items(session.claim)
                 if f"doc:{i.doc_type}" == data and i.from_relative), None)
    if item is None:
        return _checklist(session)
    session.state, session.doc_type = State.UPLOAD, item.doc_type
    session.save()
    return [Reply(texts.render("ask_file", document=item.label, help=item.help),
                  buttons=[("Ro'yxatga qaytish", "list")])]


def _file(session, m):
    if session.state not in (State.READY, State.UPLOAD) or session.claim is None:
        return [_welcome()] if session.state == State.NEW else [
            Reply("Avval telefon raqamingizni tugma orqali yuboring.", ask_contact=True)]
    if not session.claim.editable:
        return _checklist(session)
    if session.state == State.READY:
        reply = _checklist(session)[0]
        return [Reply("Avval bu qaysi hujjat ekanini tanlang, keyin faylni qayta yuboring.\n\n" + reply.text,
                      buttons=reply.buttons)]
    if m.file_error:
        return [Reply(m.file_error)]
    if _limited(f"f:{m.chat_id}", FILES_PER_HOUR, 3600):
        return [Reply("Bir soatda juda ko'p fayl yuborildi. Birozdan keyin davom eting.")]
    item = next((i for i in documents.checklist_items(session.claim) if i.doc_type == session.doc_type), None)
    if item is None:
        return _checklist(session)
    already = _all_received(session.claim)
    try:
        with transaction.atomic():
            documents.store(m.file, m.file_name or "telegram.jpg", claim=session.claim, doc_type=item.doc_type,
                            channel="telegram")
    except ValidationError as exc:
        return [Reply(" ".join(exc.messages))]
    emit("claim.documents_received", claim=str(session.claim_id), code=session.claim.code)
    replies = []
    # an album of ten photos gets one confirmation
    if not m.album or cache.add(f"tg:{require_tenant().pk}:album:{m.chat_id}:{m.album}", 1, 600):
        replies.append(Reply(texts.render("received", document=item.label),
                             buttons=[("Ro'yxatni ko'rish", "list")]))
    if not already and _all_received(session.claim):
        replies.append(Reply(texts.render("all_received", company=require_tenant().name,
                                          claim_code=session.claim.code)))
    return replies


def _all_received(claim):
    return not [i for i in documents.missing_items(claim, accepted_only=False) if i.from_relative]
