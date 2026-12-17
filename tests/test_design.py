"""The redesigned dashboard: review deadline, search, stepper, theme and logo."""
from datetime import datetime, timedelta, timezone

from claimsos.web.app import make_time_helpers, review_deadline

from .test_review import AUTH, client, submitted_claim


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_accepting_starts_the_review_clock_and_a_decision_stops_it(service):
    _, claim = submitted_claim(service)
    assert claim["accepted_at"] is None
    service.set_status(claim["id"], "accepted", notify=False)
    c = service.store.claim(claim["id"])
    assert c["accepted_at"] and c["decided_at"] is None
    service.set_status(claim["id"], "approved", notify=False)
    c = service.store.claim(claim["id"])
    assert c["decided_at"]
    service.set_status(claim["id"], "accepted", notify=False)
    c2 = service.store.claim(claim["id"])
    assert c2["decided_at"] is None and c2["accepted_at"] == c["accepted_at"]


def test_review_deadline_states():
    local = make_time_helpers(5)[0]
    base = {"status": "accepted", "decided_at": None, "updated_at": ago(0)}
    assert review_deadline({**base, "status": "in_review", "accepted_at": None}, 10, local) is None
    ok = review_deadline({**base, "accepted_at": ago(3)}, 10, local)
    assert ok["state"] == "ok" and ok["text"] == "7 kun qoldi"
    soon = review_deadline({**base, "accepted_at": ago(9)}, 10, local)
    assert soon["state"] == "soon"
    late = review_deadline({**base, "accepted_at": ago(12)}, 10, local)
    assert late["state"] == "overdue" and late["text"] == "2 kun kechikdi"
    done = review_deadline({**base, "status": "paid", "accepted_at": ago(12), "decided_at": ago(8)}, 10, local)
    assert done["state"] == "done" and done["text"] == "4 kunda ko'rib chiqildi"


def test_overdue_claim_shows_on_accepted_list_and_filter(service):
    _, claim = submitted_claim(service)
    service.set_status(claim["id"], "accepted", notify=False)
    service.store.update_claim(claim["id"], accepted_at=ago(12))
    web = client(service)
    page = web.get("/accepted", auth=AUTH).text
    assert "2 kun kechikdi" in page and claim["ref"] in page
    assert claim["ref"] in web.get("/accepted?due=overdue", auth=AUTH).text
    assert claim["ref"] not in web.get("/accepted?due=soon", auth=AUTH).text


def test_search_finds_a_claim_by_ref_and_goes_straight_to_it(service):
    _, claim = submitted_claim(service)
    web = client(service)
    r = web.get(f"/search?q={claim['ref']}", auth=AUTH, follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"].endswith(f"/claims/{claim['id']}")
    page = web.get("/search?q=hech-narsa-yoq-xyz", auth=AUTH)
    assert page.status_code == 200
    assert web.get("/search?q=%25_", auth=AUTH).status_code == 200  # LIKE wildcards are harmless


def test_every_page_renders_with_the_new_layout(service):
    _, claim = submitted_claim(service)
    web = client(service)
    for url in ["/", "/accepted", f"/claims/{claim['id']}", "/chat", "/chat/501",
                "/outbox", "/checklists", "/search?q=a"]:
        r = web.get(url, auth=AUTH)
        assert r.status_code == 200, url
        assert 'id="themeBtn"' in r.text and "/static/" in r.text, url
    page = web.get(f"/claims/{claim['id']}", auth=AUTH).text
    assert "Yuborildi" in page and "Tekshiruv" in page and "landi" in page
    service.set_status(claim["id"], "accepted", notify=False)
    page = web.get(f"/claims/{claim['id']}", auth=AUTH).text
    assert "kun qoldi" in page


def test_logo_is_served(service):
    r = client(service).get("/static/icon-dark.png")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
