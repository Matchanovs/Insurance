"""Gemini recognition, with the network call replaced by a fake."""
import json
import urllib.error

import pytest

from claimsos import gemini as gm
from claimsos.service import ClaimsService
from tests.conftest import make_image, make_pdf


def answer(**out):
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]}


@pytest.fixture
def ai_service(settings, monkeypatch):
    settings.gemini_api_key = "test-key"
    monkeypatch.setattr(gm.time, "sleep", lambda s: None)
    return ClaimsService(settings)


def fake_post(monkeypatch, fn):
    calls = []

    def post(self, payload):
        calls.append(payload)
        return fn(payload)
    monkeypatch.setattr(gm.GeminiClassifier, "_post", post)
    return calls


def test_gemini_result_is_used(ai_service, monkeypatch):
    calls = fake_post(monkeypatch, lambda p: answer(
        documents=["passport", "nonsense_id"], readable=True, problem=None,
        patient_name="Ali Valiyev", document_date=None))
    claim = ai_service.store.create_claim("email", "ali@example.com", "Ali", "vmi")
    res = ai_service.ingest_file(claim, "IMG_0001.jpg", make_image("hello"), "application/octet-stream")
    assert res.doc_types == ["passport"]          # unknown ids are dropped
    f = ai_service.store.files(claim["id"])[0]
    assert f["classified_by"] == "gemini"
    assert json.loads(f["ai_fields"]) == {"patient_name": "Ali Valiyev"}
    part = calls[0]["contents"][0]["parts"][1]["inline_data"]
    assert part["mime_type"] == "image/jpeg"       # guessed from the file name
    schema = calls[0]["generationConfig"]["responseSchema"]
    assert "medical_report" in schema["properties"]["documents"]["items"]["enum"]


def test_gemini_problem_reaches_the_reply(ai_service, monkeypatch):
    fake_post(monkeypatch, lambda p: answer(documents=["invoice"], readable=False, problem="cut_off"))
    claim = ai_service.store.create_claim("email", "ali@example.com", "Ali", "vmi")
    res = ai_service.ingest_file(claim, "chek.pdf", make_pdf("Hisob-faktura"), "application/pdf")
    assert "cut_off" in res.problems and "low_resolution" in res.problems
    reply = ai_service.reply_for(claim["id"], "email")
    assert "chek.pdf" in reply


def test_falls_back_to_rules_when_gemini_fails(ai_service, monkeypatch):
    def boom(p):
        raise urllib.error.HTTPError("u", 503, "busy", {}, None)
    calls = fake_post(monkeypatch, boom)
    claim = ai_service.store.create_claim("email", "ali@example.com", "Ali", "vmi")
    res = ai_service.ingest_file(claim, "passport.pdf", make_pdf("PASSPORT", "Pasport"), "application/pdf")
    assert len(calls) == 3                           # first try + 2 retries
    assert res.doc_types == ["passport"]
    assert ai_service.store.files(claim["id"])[0]["classified_by"] == "rules"


def test_bad_key_is_not_retried(ai_service, monkeypatch):
    def denied(p):
        raise urllib.error.HTTPError("u", 403, "denied", {}, None)
    calls = fake_post(monkeypatch, denied)
    claim = ai_service.store.create_claim("email", "ali@example.com", "Ali", "vmi")
    ai_service.ingest_file(claim, "passport.pdf", make_pdf("Pasport"), "application/pdf")
    assert len(calls) == 1


def test_gemini_runs_after_product_is_chosen(ai_service, monkeypatch):
    calls = fake_post(monkeypatch, lambda p: answer(documents=["travel_proof"], readable=True))
    claim = ai_service.store.create_claim("telegram", "42", "Ali", None)
    ai_service.ingest_file(claim, "ticket.png", make_image("Boarding pass"), "image/png")
    assert calls == []                               # no product yet, nothing to ask
    ai_service.set_product(claim["id"], "international")
    assert len(calls) == 1
    f = ai_service.store.files(claim["id"])[0]
    assert json.loads(f["doc_types"]) == ["travel_proof"] and f["classified_by"] == "gemini"


def test_empty_file_is_not_sent(ai_service, monkeypatch):
    calls = fake_post(monkeypatch, lambda p: answer(documents=[], readable=True))
    claim = ai_service.store.create_claim("email", "ali@example.com", "Ali", "vmi")
    res = ai_service.ingest_file(claim, "x.pdf", b"", "application/pdf")
    assert calls == [] and "empty" in res.problems


def test_without_key_no_gemini(service):
    assert service.gemini is None


def test_ocr_skipped_when_gemini_reads_the_photo(ai_service, monkeypatch):
    import claimsos.extract as ex
    calls = []
    monkeypatch.setattr(ex, "_ocr_image", lambda img: calls.append(1) or "")
    monkeypatch.setattr(ex, "ocr_available", lambda: True)
    monkeypatch.setattr(gm.GeminiClassifier, "_post", lambda self, payload: answer(documents=["passport"], readable=True))
    claim = ai_service.store.create_claim("telegram", "7", None, "vmi")
    res = ai_service.ingest_file(claim, "photo_1.jpg", make_image("x"), "image/jpeg")
    assert res.doc_types == ["passport"] and calls == []


def test_thinking_setting_dropped_when_model_refuses(ai_service, monkeypatch):
    import io
    sent = []

    def post(self, payload):
        sent.append(payload["generationConfig"].get("thinkingConfig"))
        if payload["generationConfig"].get("thinkingConfig"):
            raise urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b"Thinking budget is not supported"))
        return answer(documents=["passport"], readable=True)
    monkeypatch.setattr(gm.GeminiClassifier, "_post", post)
    claim = ai_service.store.create_claim("telegram", "8", None, "vmi")
    res = ai_service.ingest_file(claim, "p.pdf", make_pdf("Pasport"), "application/pdf")
    assert res.doc_types == ["passport"]
    assert sent == [{"thinkingBudget": 0}, None]
    assert ai_service.gemini.fast is False
