from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai import llm
from app.ai.fake_detect import score_review
from app.ai.insights import answer_question, fix_list
from app.ai.language import detect_language
from app.ai.safety import check_reply, detect_crisis, make_safe
from app.connectors.base import FetchedItem, parse_time
from app.db import session_scope
from app.main import app
from app.messaging.base import ConsoleNotifier
from app.models import Alert, Business, Contact, LinkTap, RecoveryTask, Review, ReviewRequest, utcnow
from app.services import links, owner_chat, review_requests
from app.services.processing import ingest, process_new


def make_biz(db, **kw):
    spec = dict(code="demo", name="Demo Cafe", kind="restaurant", signature="– Team Demo", review_url="https://example.com/review",
                owner_telegram_chat_id="chat-1", known_items=["biryani", "dosa"], staff_names=["Ravi"])
    spec.update(kw)
    b = Business(**spec)
    db.add(b)
    db.flush()
    return b


def add(db, biz, *rows):
    items = [FetchedItem(platform=p, external_id=f"x{i}-{p}-{t[:5]}", author_name=a, rating=r, text=t, posted_at=utcnow() - timedelta(hours=h))
             for i, (p, a, r, t, h) in enumerate(rows)]
    new = ingest(db, biz, items)
    process_new(db, biz, new)
    return new


# Language and safety -------------------------------------------------------

def test_language_detection():
    assert detect_language("Semma taste, romba nalla irukku") == "Tanglish"
    assert detect_language("Khana bahut accha tha") == "Hinglish"
    assert detect_language("Oota tumba chennagide") == "Kanglish"
    assert detect_language("சாப்பாடு மிகவும் நன்றாக இருந்தது") == "Tamil"
    assert detect_language("ಊಟ ತುಂಬಾ ಚೆನ್ನಾಗಿದೆ") == "Kannada"
    assert detect_language("Great food and service") == "English"


def test_crisis_detection():
    assert "food safety" in detect_crisis("I got food poisoning after dinner")
    assert "legal threat" in detect_crisis("I will go to consumer court")
    assert detect_crisis("Lovely biryani") == []


def test_clinic_reply_is_made_safe():
    with session_scope() as db:
        clinic = make_biz(db, code="c1", kind="clinic")
        reply = "Sorry your treatment last Tuesday hurt, Dr. Kumar will call you."
        assert any(p.startswith("clinic") for p in check_reply(clinic, reply))
        safe, problems = make_safe(clinic, reply)
        assert "treatment" not in safe and not problems


def test_incentive_is_flagged():
    with session_scope() as db:
        biz = make_biz(db)
        assert any("refund" in p or "return" in p for p in check_reply(biz, "We will give you a 20% off coupon next time."))


# Pipeline and routing -------------------------------------------------------

def test_routing_happy_unhappy_and_crisis():
    ConsoleNotifier.outbox.clear()
    with session_scope() as db:
        biz = make_biz(db, auto_approve_positive=True)
        happy, unhappy, crisis = add(
            db, biz,
            ("google", "Priya R", 5, "Delicious biryani, Ravi was very friendly!", 5),
            ("google", "Rahul", 2, "Service was very slow, we waited 40 minutes.", 4),
            ("google", "Vikram", 1, "Got food poisoning after eating here.", 3),
        )
        assert happy.sentiment == "happy" and happy.status == "ready_to_paste"  # manual platform: owner pastes
        assert {"name": "Ravi", "polarity": "positive"} in happy.staff_mentions
        assert unhappy.status == "pending_approval"
        assert db.scalar(select(RecoveryTask).where(RecoveryTask.review_id == unhappy.id))
        assert crisis.is_crisis and crisis.status == "pending_approval"
        alert = db.scalar(select(Alert).where(Alert.review_id == crisis.id))
        assert alert.urgent and alert.kind == "crisis"
    assert any("URGENT" in m["text"] for m in ConsoleNotifier.outbox)


def test_llm_failure_falls_back_to_rules(monkeypatch):
    class Broken(llm.BaseLLM):
        def complete(self, *a, **k):
            raise llm.LLMError("quota exceeded")

    monkeypatch.setattr(llm, "get_llm", lambda: Broken())
    with session_scope() as db:
        biz = make_biz(db)
        (r,) = add(db, biz, ("google", "Asha", 5, "Great dosa!", 1))
        assert r.sentiment == "happy" and r.draft_reply


def test_rating_change_resolves_recovery_task():
    with session_scope() as db:
        biz = make_biz(db)
        (r,) = add(db, biz, ("google", "Rahul", 2, "Slow service", 2))
        ingest(db, biz, [FetchedItem(platform="google", external_id=r.external_id, rating=4, text="Slow service, but they called and fixed it")])
        task = db.scalar(select(RecoveryTask).where(RecoveryTask.review_id == r.id))
        assert task.status == "resolved" and task.rating_after == 4


def test_fake_review_burst_is_flagged():
    with session_scope() as db:
        biz = make_biz(db)
        rs = add(db, biz, ("google", "user8231", 1, "Worst", 1), ("google", "abc4471", 1, "Bad service", 2), ("google", "zz9", 1, "", 3))
        score, reasons = score_review(db, rs[0])
        assert score >= 0.5 and any("burst" in x for x in reasons)


# Owner chat -------------------------------------------------------------------

def test_owner_chat_link_approve_edit_skip():
    with session_scope() as db:
        biz = make_biz(db, owner_telegram_chat_id="")
        code = biz.link_code
        add(db, biz, ("google", "Rahul", 2, "Service was slow.", 2), ("google", "Deepa", 2, "Food was cold.", 1))
    assert "Connected" in owner_chat.link_owner("telegram", "tg-42", code)
    assert "didn't match" in owner_chat.link_owner("telegram", "tg-99", "demo-wrong")
    with session_scope() as db:
        a1, a2 = db.scalars(select(Alert).order_by(Alert.id)).all()
    first = owner_chat.handle_button("telegram", "tg-42", "approve", a1.id)
    assert "Saved" in first or "Posted" in first
    assert "Already handled" in owner_chat.handle_button("telegram", "tg-42", "approve", a1.id)
    assert "isn't linked" in owner_chat.handle_button("telegram", "stranger", "approve", a2.id)
    assert "Send the new reply" in owner_chat.handle_button("telegram", "tg-42", "edit", a2.id)
    assert "new version" in owner_chat.handle_text("telegram", "tg-42", "say sorry and that the kitchen has been told")
    with session_scope() as db:
        r2 = db.get(Review, a2.review_id)
        assert "Kitchen has been told" in r2.draft_reply or "kitchen has been told" in r2.draft_reply
        new_alert = db.scalars(select(Alert).order_by(Alert.id.desc())).first()
    assert "Skipped" in owner_chat.handle_button("telegram", "tg-42", "skip", new_alert.id)
    assert "fix list" in owner_chat.handle_text("telegram", "tg-42", "fix").lower()


# Review requests and links ---------------------------------------------------

def test_redirect_has_no_gating_and_counts_taps():
    with session_scope() as db:
        biz = make_biz(db)
        link = links.create_link(db, biz, "Table 1")
        code = link.code
    client = TestClient(app)
    r = client.get(f"/r/{code}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://example.com/review"
    assert client.get(f"/qr/{code}.png").headers["content-type"] == "image/png"
    with session_scope() as db:
        assert db.scalar(select(LinkTap).where(LinkTap.link_id == link.id))


def test_review_requests_need_consent_and_respect_limits():
    with session_scope() as db:
        biz = make_biz(db)
        csv_text = "name,phone,consent\nA,919800000001,yes\nB,919800000002,no\nC,919800000003,yes\n"
        assert review_requests.import_contacts(db, biz, csv_text)["added"] == 3
        db.scalar(select(Contact).where(Contact.phone == "919800000003")).opted_out = True
        assert review_requests.send_requests(db, biz)["sent"] == 1
        assert review_requests.send_requests(db, biz)["sent"] == 0  # 30-day limit
        assert len(db.scalars(select(ReviewRequest)).all()) == 1


# Insights ---------------------------------------------------------------------

def test_fix_list_and_questions():
    with session_scope() as db:
        biz = make_biz(db)
        add(db, biz, ("google", "A", 2, "Very slow service, waited long.", 2), ("google", "B", 1, "Slow service and rude waiter.", 26),
            ("google", "C", 5, "Breakfast dosa was excellent.", 50))
        items = fix_list(db, biz)
        assert items and items[0]["issue"] in ("service", "wait time") and items[0]["count"] == 2
        assert "mention" in answer_question(db, biz, "what do people say about the dosa?")


# Web ----------------------------------------------------------------------------

def test_api_and_dashboard_auth():
    client = TestClient(app)
    assert client.get("/api/businesses").status_code == 401
    r = client.post("/api/businesses", headers={"X-Admin-Token": "test-admin"}, json={"code": "cafe", "name": "Cafe", "review_url": "https://e.com/r"})
    assert r.status_code == 200
    token = r.json()["dashboard"].split("token=")[1]
    imp = client.post("/api/businesses/cafe/reviews/import", headers={"X-Admin-Token": "test-admin"},
                      json=[{"author": "Ravi", "rating": 1, "text": "Dirty tables and slow service"}])
    assert imp.json()["imported"] == 1
    assert client.get("/dashboard/cafe?token=wrong").status_code == 403
    page = client.get(f"/dashboard/cafe?token={token}")
    assert page.status_code == 200 and "Waiting for you (1)" in page.text


def test_parse_meta_and_google_times():
    assert parse_time("2026-12-01T10:00:00+0000").hour == 10
    assert parse_time("2026-12-01T10:00:00.123456789Z").minute == 0
