"""Phase 3: files, text recognition, checklist."""
import io

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from PIL import Image

from apps.claims.models import Status
from apps.documents import services
from apps.documents.extraction import bank_notice, death_certificate
from apps.documents.files import prepare
from apps.documents.models import Document
from apps.documents.ocr import detect_language, read_text
from apps.documents.tasks import recognise

from .helpers import D, accept_documents, approved, drain, fake, image, make_claim, page, upload_file

PDF, JPG = "application/pdf", "image/jpeg"


# --- files ----------------------------------------------------------------------------------------------------
def test_accepted_files_are_judged_by_content():
    assert prepare(fake("bank_notice.pdf"), "x.txt")[1:] == (PDF, ".pdf")
    assert prepare(image(), "x.pdf")[1:] == ("image/png", ".png")
    out = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(out, "HEIF")
    data, mime, extension = prepare(out.getvalue(), "IMG.HEIC")
    assert (mime, extension, data[:3]) == (JPG, ".jpg", b"\xff\xd8\xff")


@pytest.mark.parametrize("data", [b"", b"MZ\x90 exe", b"<html><script>", b"%PDF-1.4 broken", b"\xff\xd8\xff broken",
                                  b"\x89PNG\r\n\x1a\n broken", b"PK\x03\x04"])
def test_other_files_are_refused(data):
    with pytest.raises(ValidationError):
        prepare(data, "hujjat.pdf")


def test_size_limit(settings):
    settings.MAX_UPLOAD_MB = 0
    with pytest.raises(ValidationError, match="katta"):
        prepare(image(), "xat.png")


def test_upload_page_reports_each_file(world):
    claim = make_claim(world)
    client = world.client(world.specialist)
    url = f"/documents/claim/{claim.pk}/upload/"
    good = image()
    html = page(client.post(url, {"files": [upload_file("xat.png", good), upload_file("b.exe", b"MZ"),
                                            upload_file("c.png", good)], "doc_type": "application"}, follow=True))
    assert "1 ta fayl yuklandi" in html and "b.exe: Faqat PDF" in html and "c.png: Bu fayl allaqachon" in html
    with world.as_system():
        document = Document.objects.get()
        assert document.original_name == "xat.png" and "xat.png" not in document.file.name
        assert str(world.tenant.pk) in document.file.name


def test_file_links(world, other_world):
    claim = make_claim(world)
    with world.as_user(world.specialist):
        document = services.upload(claim, fake("bank_notice.pdf"), "xat.pdf", "bank_notice")
    client = world.client(world.specialist)
    url = client.get(f"/documents/{document.pk}/").context["url"]
    response = client.get(url)
    assert b"".join(response.streaming_content) == fake("bank_notice.pdf")
    assert response["Content-Type"] == PDF and response["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in response["Cache-Control"]
    for other in (world.finance, world.member, other_world.specialist):  # somebody else's link
        assert world.client(other).get(url).status_code == 403
    from apps.documents.signing import file_url

    for other in (world.finance, world.member, other_world.specialist):  # own link, but no right to this claim
        assert world.client(other).get(file_url("document", document.pk, other)).status_code == 404
    assert client.get(url[:-3] + "xx/").status_code == 403


def test_file_link_expires(world, settings):
    claim = make_claim(world)
    with world.as_user(world.specialist):
        document = services.upload(claim, image(), "a.png")
    client = world.client(world.specialist)
    url = client.get(f"/documents/{document.pk}/").context["url"]
    settings.FILE_URL_SECONDS = -1
    assert "muddati tugagan" in page(client.get(url), 403)


# --- recognition ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "mime"), [("bank_notice.pdf", PDF), ("bank_notice_scan.jpg", JPG)])
def test_bank_notice_fields(name, mime):
    text = read_text(fake(name), mime)
    assert detect_language(text) == "uz-Latn"
    data = bank_notice(text)
    assert (data["notice_date"], data["bank_name"]) == ("2026-03-15", "«Namuna Bank» ATB")
    b, = data["borrowers"]
    assert b["full_name"] == "Karimov Alisher Botirovich" and b["birth_date"] == "1978-05-12"
    assert (b["loan_contract_number"], b["phones"]) == ("KR-884512", ["+998901234567"])
    assert [b[k] for k in ("loan_amount", "principal", "interest", "total")] == [
        "5000000.00", "2000000.00", "24124.15", "2024124.19"]
    assert b["confidence"]["total"] > 0.9


def test_notice_about_several_people():
    data = bank_notice(read_text(fake("bank_notice_many.pdf"), PDF))
    assert [(b["full_name"], b["loan_contract_number"], b["principal"], b["total"]) for b in data["borrowers"]] == [
        ("Karimov Alisher Botirovich", "KR-884512", "2000000.00", "2024124.19"),
        ("Yo'ldosheva Nargiza Anvarovna", "KR-770031", "8450300.50", "8562340.60"),
        ("Tursunov Jahongir Olimovich", "KR-651120", "900000.00", "900000.00")]


def test_notice_in_cyrillic_and_russian():
    text = ("«Намуна Банк» АТБ\n15.03.2026 й.\nҚарз олувчи: Каримов Алишер Ботирович\n"
            "Кредит шартномаси рақами: КШ-77/12\n"
            "Асосий қарз: 1 000,50\nФоиз: 0,50\nЖами: 1 001,00\n")
    b, = bank_notice(text)["borrowers"]
    assert (b["full_name"], b["loan_contract_number"], b["principal"], b["total"]) == (
        "Каримов Алишер Ботирович", "КШ-77/12", "1000.50", "1001.00")
    text = ("Заемщик: Каримов Алишер\nКредитный договор № 12-345\nОсновной долг: 5 000,00\nПроценты: 10,00\n"
            "Итого: 5 010,00\n")
    b, = bank_notice(text)["borrowers"]
    assert (b["loan_contract_number"], b["total"]) == ("12-345", "5010.00")


def test_unrelated_text_gives_nothing():
    assert bank_notice("Assalomu alaykum, 12.03.2026 kuni uchrashamiz.")["borrowers"] == []
    assert death_certificate("Oddiy matn") == {}


def test_death_certificate_scan():
    text = read_text(fake("death_certificate.jpg"), JPG)
    assert detect_language(text) == "uz-Cyrl"
    assert death_certificate(text) == {
        "event_date": "2026-03-01", "registry_act_date": "2026-03-03", "death_certificate_date": "2026-03-03",
        "death_certificate_number": "I-TN № 0123456", "certificate_full_name": "Каримов Алишер Ботирович"}


def test_recognition_offers_unconfirmed_values(world, django_capture_on_commit_callbacks):
    claim = make_claim(world)
    with django_capture_on_commit_callbacks(execute=True), world.as_user(world.specialist):
        services.upload(claim, fake("bank_notice_many.pdf"), "xat.pdf", "bank_notice")
        services.upload(claim, fake("death_certificate.jpg"), "guvohnoma.jpg", "death_certificate")
    with django_capture_on_commit_callbacks(execute=True):
        drain()
    with world.as_system():
        assert set(Document.objects.values_list("ocr_status", flat=True)) == {"done"}
        loan = claim.loans.get()  # only this person's row out of three
        assert (loan.loan_contract_number, loan.total_stated, loan.confirmed) == ("KR-884512", D("2024124.19"), False)
        assert loan.difference == D("0.04")
        fact = claim.facts.get(field="event_date")
        assert (fact.value, fact.confirmed_by, fact.source_document.original_name) == (
            "2026-03-01", None, "guvohnoma.jpg")
        claim.refresh_from_db()
        assert claim.payout_amount == D("2024124.19")
    html = page(world.client(world.specialist).get(f"/claims/{claim.pk}/?tab=facts"))
    assert ">tekshiring<" in html and "farq 0,04" in html


def test_unreadable_file_does_not_break_the_claim(world):
    claim = make_claim(world)
    with world.as_user(world.specialist):
        document = services.upload(claim, fake("bank_notice.pdf"), "a.pdf", "bank_notice")
        document.file.storage.delete(document.file.name)
    recognise(str(document.pk))
    with world.as_system():
        document.refresh_from_db()
        assert document.ocr_status == "failed"
    page(world.client(world.specialist).get(f"/claims/{claim.pk}/"))


# --- checklist ------------------------------------------------------------------------------------------------
def test_complete_checklist_moves_the_claim_on(world):
    claim = accept_documents(world, make_claim(world), skip=("application",))
    assert claim.status == Status.DOCS_COLLECTING
    client = world.client(world.specialist)
    client.post(f"/documents/claim/{claim.pk}/upload/", {
        "files": [upload_file(data=image(500))], "doc_type": "application"})
    with world.as_system():
        document = Document.objects.get(doc_type="application")
    url = f"/documents/{document.pk}/review/"
    client.post(url, {"action": "accept", "doc_type": "application"})
    claim.refresh_from_db()
    assert claim.status == Status.UNDER_REVIEW
    # and back when an accepted document turns out to be wrong
    assert "sababini yozing" in page(client.post(url, {"action": "reject", "doc_type": "application"}, follow=True))
    client.post(url, {"action": "reject", "doc_type": "application", "reason": "Imzo yo'q"})
    claim.refresh_from_db()
    assert claim.status == Status.DOCS_COLLECTING
    html = page(client.get(f"/claims/{claim.pk}/?tab=documents"))
    assert "Imzo yo&#x27;q" in html and "Rad etilgan" in html


def test_type_must_be_chosen_before_accepting(world):
    claim = make_claim(world)
    with world.as_user(world.specialist):
        document = services.upload(claim, image(), "a.png")
        with pytest.raises(ValidationError, match="turini tanlang"):
            services.review(document.pk, True)
        with pytest.raises(ValidationError):
            services.set_type(document.pk, "yo'q_tur")
        services.set_type(document.pk, "application")
        assert services.review(document.pk, True).review_status == "accepted"


def test_disability_has_its_own_list(world):
    claim = make_claim(world, "disability")
    with world.as_system():
        types = {i.doc_type: i.required for i in services.checklist_items(claim)}
    assert types == {"bank_notice": True, "tmek_conclusion": True, "passport_insured": True, "application": True,
                     "medical_documents": False}


def test_no_documents_after_committee(world):
    claim = approved(world)
    with world.as_user(world.specialist):
        with pytest.raises(ValidationError):
            services.upload(claim, image(300), "a.png")
        with pytest.raises(ValidationError):
            services.review(claim.documents.first().pk, False, "sabab")
    with world.as_user(world.finance), pytest.raises(PermissionDenied):
        services.upload(claim, image(301), "a.png")
