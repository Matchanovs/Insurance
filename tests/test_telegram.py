"""Phase 5: the bot. The conversation is tested directly, the network part against a fake Telegram server."""
import asyncio
import threading
import time
from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.claims import services as claims
from apps.claims.models import Claim, PendingAction
from apps.committee import services as committee
from apps.documents import services as documents
from apps.documents.models import Document
from apps.events.models import OutboxEvent
from apps.telegram_bot import flow, runner, services
from apps.telegram_bot.flow import Incoming
from apps.telegram_bot.models import BotSession, LinkToken, OutgoingMessage, TelegramBot
from apps.telegram_bot.tasks import send_due_reminders
from apps.tenants.context import tenant_context

from .fake_telegram import TOKEN, FakeTelegram
from .helpers import accept_documents, drain, image, in_committee, make_claim, page

CHAT = 555001


@pytest.fixture
def telegram(settings):
    server = FakeTelegram()
    settings.TELEGRAM_API = server.url
    yield server
    server.close()


def add_bot(world, token=TOKEN):
    with world.as_user(world.admin):
        return TelegramBot.objects.create(bot_token=token, token_hash=services.digest(token), username="sinov_bot")


def say(world, chat=CHAT, **what):
    with tenant_context(world.tenant, None, "telegram"):  # as runner.py does
        return flow.handle(Incoming(chat_id=chat, user_id=chat, **what))


def text_of(replies):
    return "\n".join(r.text for r in replies)


def make_link(world, claim):
    with world.as_user(world.specialist):
        return services.claim_link(claim).split("start=")[1]


def connect(world, claim, chat=CHAT, phone="+998901234567"):
    say(world, chat, text=f"/start {make_link(world, claim)}")
    return say(world, chat, contact_phone=phone, contact_user_id=chat)


# --- conversation -----------------------------------------------------------------------------------------------
def test_from_link_to_all_documents(world):
    add_bot(world)
    claim = make_claim(world, applicant_name="Karimova Lola", applicant_phone="901234567")
    hello = say(world, text=f"/start {make_link(world, claim)}")
    assert "ta'ziya" in hello[0].text and claim.code in hello[0].text and hello[0].ask_contact
    replies = say(world, contact_phone="998901234567", contact_user_id=CHAT)
    listing = replies[-1]
    assert "⏳ O'lim guvohnomasi" in listing.text and "Bank ma'lumotnomasi" not in listing.text
    keys = [d for _, d in listing.buttons]
    assert keys == ["doc:death_certificate", "doc:medical_death_certificate", "doc:passport_insured",
                    "doc:passport_applicant", "doc:application"]
    last = None
    for i, key in enumerate(keys):
        assert "yuboring" in text_of(say(world, button=key))
        last = say(world, file=image(i), file_name="telegram-rasm.jpg")
        assert "Qabul qilindi" in last[0].text
    assert "hamma hujjatlar keldi" in last[-1].text
    # more pages of the same document are welcome
    assert "Qabul qilindi" in text_of(say(world, file=image(50)))
    assert "allaqachon" in text_of(say(world, file=image(50)))
    with world.as_system():
        assert claim.documents.count() == 6
        d = claim.documents.first()
        assert (d.channel, d.review_status) == ("telegram", "pending")
        claim.refresh_from_db()
        assert claim.applicant.telegram_chat_id == CHAT and claim.applicant.phones == "901234567"
        assert claim.status == "DOCS_COLLECTING"  # only a specialist's review counts
        assert AuditLog.objects.filter(via="telegram", action="document.uploaded").count() == 6


def test_link_works_once_and_for_14_days(world):
    add_bot(world)
    claim = make_claim(world)
    token = make_link(world, claim)
    assert make_link(world, claim) == token  # shown again until used
    say(world, text=f"/start {token}")
    assert "ta'ziya" in text_of(say(world, text=f"/start {token}"))  # the same person may tap it twice
    assert "eskirgan" in text_of(say(world, 777, text=f"/start {token}"))
    fresh = make_link(world, claim)
    assert fresh != token
    with world.as_system():
        LinkToken.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    assert "eskirgan" in text_of(say(world, 888, text=f"/start {fresh}"))
    assert "eskirgan" in text_of(say(world, 888, text="/start yolgon"))


def test_claim_code_needs_the_right_phone(world):
    add_bot(world)
    claim = make_claim(world, applicant_name="Lola", applicant_phone="+998 90 123 45 67")
    right = say(world, text=claim.code.lower())
    wrong = say(world, 777, text="K-1999-9999")
    assert right[0].text.replace(claim.code, "X") == wrong[0].text.replace("K-1999-9999", "X")
    refused = say(world, contact_phone="+998977777777", contact_user_id=CHAT)
    assert text_of(refused) == text_of(say(world, 777, contact_phone="+998901234567", contact_user_id=777))
    assert "topilmadi" in text_of(refused)
    say(world, text=claim.code)
    assert "raqamingiz qabul qilindi" in text_of(say(world, contact_phone="+998901234567", contact_user_id=CHAT))
    with world.as_system():
        assert BotSession.objects.get(chat_id=CHAT).state == "ready"
    # guessing codes is limited
    for _ in range(6):
        with world.as_system():
            BotSession.objects.filter(chat_id=777).update(state="new")
        answer = text_of(say(world, 777, text="K-2026-0001"))
    assert "Juda ko'p urinish" in answer


def test_somebody_elses_contact_is_refused(world):
    add_bot(world)
    say(world, text=f"/start {make_link(world, make_claim(world))}")
    reply = say(world, contact_phone="+998901234567", contact_user_id=999)
    assert "o'zingizning raqamingizni" in reply[0].text and reply[0].ask_contact


def test_files_out_of_order(world):
    add_bot(world)
    claim = make_claim(world)
    assert "havolani oching" in text_of(say(world, file=image()))
    say(world, text=f"/start {make_link(world, claim)}")
    assert "telefon raqamingizni" in text_of(say(world, file=image()))
    say(world, contact_phone="901112233", contact_user_id=CHAT)
    assert "qaysi hujjat" in text_of(say(world, file=image()))
    say(world, button="doc:application")
    assert "Faqat PDF" in text_of(say(world, file=b"MZ virus", file_name="a.pdf"))
    assert "MB dan katta" in text_of(say(world, file_error="Fayl 20 MB dan katta."))
    assert "✅ Ariza" not in text_of(say(world, button="list"))
    assert "hujjatni tanlang" in text_of(say(world, button="doc:bank_notice"))  # not a relative's document
    with world.as_system():
        assert Document.objects.count() == 0
        assert claim.applicant is None
        claim.refresh_from_db()
        assert claim.applicant.phones == "+901112233"


def test_album_gets_one_confirmation(world):
    add_bot(world)
    connect(world, make_claim(world))
    say(world, button="doc:passport_insured")
    answers = [say(world, file=image(i), album="A1") for i in range(4)]
    assert [len(a) for a in answers] == [1, 0, 0, 0]
    with world.as_system():
        assert Document.objects.filter(doc_type="passport_insured").count() == 4


def test_flood_is_limited(world):
    add_bot(world)
    answers = [say(world, text="salom") for _ in range(40)]
    assert sum(bool(a) for a in answers) == 31 and "Juda ko'p xabar" in answers[30][0].text


def test_nothing_after_the_claim_left_collecting(world):
    add_bot(world)
    claim = make_claim(world)
    connect(world, claim)
    with world.as_system():
        Claim.objects.update(status="COMMITTEE_REVIEW")
    assert "yuborilgan" in text_of(say(world, button="doc:application"))
    assert "yuborilgan" in text_of(say(world, file=image()))


def test_links_belong_to_one_company(world, other_world):
    add_bot(world)
    token = make_link(world, make_claim(world))
    assert "eskirgan" in text_of(say(other_world, text=f"/start {token}"))


# --- outgoing ---------------------------------------------------------------------------------------------------
def test_messages_are_sent_once_and_recorded(world, telegram):
    add_bot(world)
    claim = make_claim(world)
    connect(world, claim)
    with world.as_user(world.specialist):
        document = documents.upload(claim, image(), "a.png", "application")
        documents.review(document.pk, False, "Rasm xira {reason}")
    drain()
    sent, = telegram.sent(CHAT)
    assert "«Ariza»" in sent["text"] and "Rasm xira {reason}" in sent["text"]
    with world.as_system():
        event = OutboxEvent.objects.get(type="telegram.send")
        services.deliver(event)  # the worker may repeat an event
        assert OutgoingMessage.objects.get().status == "sent"
    assert len(telegram.sent()) == 1
    assert "Rasm xira" in page(world.client(world.specialist).get(f"/claims/{claim.pk}/?tab=history"))


@pytest.mark.parametrize(("code", "permanent"), [(403, True), (500, False), (429, False)])
def test_failed_sending(world, telegram, code, permanent):
    add_bot(world)
    claim = make_claim(world)
    connect(world, claim)
    telegram.fail["sendMessage"] = code
    with world.as_user(world.specialist):
        services.send_reminder(claim)
    drain()
    with world.as_system():
        event = OutboxEvent.objects.get(type="telegram.send")
        if permanent:
            message = OutgoingMessage.objects.get()
            assert message.status == "failed" and "to'xtatgan" in message.error and event.processed_at
            assert TOKEN not in message.error
        else:
            assert not OutgoingMessage.objects.exists() and event.available_at > timezone.now()


def test_status_updates_for_the_relative(world, telegram):
    add_bot(world)
    claim = in_committee(world)
    with world.as_system():
        claim.applicant.telegram_chat_id = CHAT
        claim.applicant.save()
    with world.as_user(world.member):
        committee.vote(claim, "return", "ichki izoh")
    drain()
    texts = [m["text"] for m in telegram.sent(CHAT)]
    assert not any("ichki izoh" in t or "qaytar" in t for t in texts)


def test_reminder_button_needs_a_connected_relative(world, telegram):
    client = world.client(world.specialist)
    claim = make_claim(world, applicant_name="Lola")
    url = f"/telegram/claim/{claim.pk}/remind/"
    assert "botni ochmagan" in page(client.post(url, follow=True))
    add_bot(world)
    connect(world, claim)
    assert "Eslatma yuborilmoqda" in page(client.post(url, follow=True))
    drain()
    assert "O'lim guvohnomasi" in telegram.sent(CHAT)[0]["text"]
    assert world.client(world.finance).post(url).status_code in (403, 404)


def test_automatic_reminders_every_three_days(world, telegram):
    add_bot(world)
    claim = make_claim(world)
    connect(world, claim)
    noon = timezone.localtime().replace(hour=12)
    assert send_due_reminders(noon) == 0  # opened today
    with world.as_system():
        Claim.objects.update(created_at=noon - timedelta(days=4))
    assert send_due_reminders(noon.replace(hour=3)) == 0  # not at night
    for _ in range(2):
        send_due_reminders(noon)
        drain()
    assert len(telegram.sent()) == 1
    with world.as_system():
        Claim.objects.update(last_reminder_at=noon - timedelta(days=3, minutes=1))
        world.tenant.settings = {"auto_reminder": False}
        world.tenant.save()
    assert send_due_reminders(noon) == 0
    with world.as_system():
        world.tenant.settings = {}
        world.tenant.save()
    assert send_due_reminders(noon) == 1


def test_ai_reminder_waits_for_a_person(world, telegram):
    add_bot(world)
    claim = make_claim(world)
    connect(world, claim)
    with world.as_user(world.specialist, via="mcp"):
        claims.propose_reminder(claim, "Hujjat kutyapmiz")
    drain()
    assert telegram.sent() == []
    with world.as_user(world.specialist, via="mcp"), pytest.raises(PermissionDenied):
        claims.decide_action(PendingAction.objects.get().pk, True)
    client = world.client(world.specialist)
    assert "Hujjat kutyapmiz" in page(client.get("/claims/ai/"))
    with world.as_system():
        action = PendingAction.objects.get()
    client.post(f"/claims/ai/{action.pk}/", {"decision": "confirm"})
    client.post(f"/claims/ai/{action.pk}/", {"decision": "confirm"})
    drain()
    assert [m["text"] for m in telegram.sent()] == ["Hujjat kutyapmiz"]


def test_staff_can_connect(world, telegram):
    add_bot(world)
    client = world.client(world.member)
    link = client.post("/telegram/connect/").context["link"]
    assert "Tayyor" in text_of(say(world, 42, text=f"/start {link.split('start=')[1]}"))
    claim = in_committee(world)
    drain()
    text, = [m["text"] for m in telegram.sent(42)]
    assert claim.code in text and "Karimov" not in text and f"/claims/{claim.pk}/" in text


# --- administration ----------------------------------------------------------------------------------------------
def test_bot_settings_page(world, other_world, telegram):
    client = world.client(world.admin)
    response = client.post("/settings/bots/new/", {"new_token": TOKEN, "is_active": "on"}, follow=True)
    assert TOKEN not in page(response)
    with world.as_system():
        bot = TelegramBot.objects.get()
        assert bot.bot_token == TOKEN
    html = page(client.post(f"/telegram/bot/{bot.pk}/test/", follow=True))
    assert "@sinov_bot" in html and TOKEN not in html
    taken = other_world.client(other_world.admin).post("/settings/bots/new/", {"new_token": TOKEN, "is_active": "on"})
    assert "ulangan" in page(taken)
    telegram.fail["getMe"] = 401
    assert "Token noto&#x27;g&#x27;ri" in page(client.post(f"/telegram/bot/{bot.pk}/test/", follow=True))


# --- through the network ------------------------------------------------------------------------------------------
def wait_for(check, seconds=8):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return
        time.sleep(0.03)
    raise AssertionError("timeout")


@pytest.mark.django_db(transaction=True)
def test_polling_bot_end_to_end(telegram):
    from .conftest import World

    world = World("Gamma Life")
    add_bot(world)
    claim = make_claim(world)
    token = make_link(world, claim)
    stop = threading.Event()

    async def main():
        task = asyncio.create_task(runner.run_all(refresh_seconds=0.1))
        while not stop.is_set():
            await asyncio.sleep(0.02)
        task.cancel()

    thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
    thread.start()
    try:
        telegram.message(CHAT, text=f"/start {token}", entities=[])
        wait_for(lambda: len(telegram.sent(CHAT)) == 1)
        assert "request_contact" in str(telegram.sent()[0]["reply_markup"])
        telegram.message(CHAT, contact={"phone_number": "+998901234567", "first_name": "Lola", "user_id": CHAT})
        wait_for(lambda: len(telegram.sent(CHAT)) == 3)
        assert "doc:application" in str(telegram.sent()[2]["reply_markup"])
        telegram.press(CHAT, "doc:application")
        wait_for(lambda: len(telegram.sent(CHAT)) == 4)
        telegram.photo(CHAT, "ariza", image(7))
        wait_for(lambda: len(telegram.sent(CHAT)) == 5)
        assert "Qabul qilindi" in telegram.sent()[4]["text"]
        telegram.message(CHAT, document={"file_id": "katta", "file_unique_id": "k", "file_size": 50_000_000,
                                         "file_name": "katta.pdf"})
        wait_for(lambda: len(telegram.sent(CHAT)) == 6)
        assert "20 MB dan katta" in telegram.sent()[5]["text"]
        telegram.message(CHAT, voice={"file_id": "v", "file_unique_id": "v", "duration": 1})
        wait_for(lambda: "Faqat rasm" in telegram.sent()[-1]["text"])
    finally:
        stop.set()
        thread.join(5)
    with world.as_system():
        document = Document.objects.get()
        assert document.doc_type == "application" and document.file.read() == image(7)


@pytest.mark.django_db(transaction=True)
def test_webhook_mode(telegram, settings, client):
    from .conftest import World

    settings.TELEGRAM_MODE = "webhook"
    world = World("Delta Life")
    bot = add_bot(world)
    with world.as_user(world.admin):
        services.check_bot(bot)
        secret = services.webhook_secret(bot)
    assert telegram.calls[-1][0] == "setWebhook" and telegram.calls[-1][1]["secret_token"] == secret
    update = telegram.message(CHAT, text="salom")
    url = f"/telegram/{bot.pk}/"
    assert client.post(url, update, content_type="application/json").status_code == 404
    header = {"X-Telegram-Bot-Api-Secret-Token": secret}
    assert client.post(url, update, content_type="application/json", headers=header).status_code == 200
    assert "Assalomu alaykum" in telegram.sent(CHAT)[0]["text"]
    settings.TELEGRAM_MODE = "polling"
    assert client.post(url, update, content_type="application/json", headers=header).status_code == 404


def test_link_page_and_permissions(world):
    claim = make_claim(world)
    client = world.client(world.specialist)
    assert "Telegram bot ulanmagan" in page(client.get(f"/claims/{claim.pk}/"))
    add_bot(world)
    page(client.post(f"/telegram/claim/{claim.pk}/link/", follow=True))
    assert "https://t.me/sinov_bot?start=" in page(client.get(f"/claims/{claim.pk}/"))
    with world.as_user(world.member), pytest.raises(PermissionDenied):
        services.claim_link(claim)
    accept_documents(world, claim)
    with world.as_user(world.specialist), pytest.raises(ValidationError):
        services.send_reminder(claim)
