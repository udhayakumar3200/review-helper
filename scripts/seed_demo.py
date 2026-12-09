"""Creates three demo businesses (restaurant, hotel, clinic) with realistic reviews and runs the full pipeline.
Usage: python -m scripts.seed_demo        (add --reset to start from an empty database)"""
import random
import sys
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db import Base, engine, init_db, session_scope
from app.models import Business, Competitor, CompetitorSnapshot, LinkTap, ReviewRequest, utcnow
from app.connectors.base import FetchedItem
from app.services import links, review_requests
from app.services.owner_chat import handle_button
from app.services.processing import ingest, process_new
from app.models import Alert

random.seed(7)
IST = timedelta(hours=5, minutes=30)


def at(days_ago: int, ist_hour: int, weekday: int | None = None) -> datetime:
    """A time `days_ago` days back at the given India hour, optionally moved to a weekday (0=Mon..6=Sun)."""
    d = utcnow() - timedelta(days=days_ago)
    if weekday is not None:
        d -= timedelta(days=(d.weekday() - weekday) % 7)
    local = d.replace(hour=ist_hour, minute=random.randint(0, 59), second=0, microsecond=0)
    return local - IST


RESTAURANT = dict(
    code="annapoorna-blr", name="Annapoorna Kitchen", kind="restaurant", city="Bengaluru",
    tone="warm, homely and polite, like a family-run South Indian restaurant", signature="– Team Annapoorna",
    sample_replies=["Thank you so much, Priya! So happy you loved the ghee roast. See you again soon! – Team Annapoorna"],
    staff_names=["Ravi", "Lakshmi", "Manoj"], known_items=["biryani", "ghee roast", "filter coffee", "paneer tikka", "meals", "dosa"],
    auto_approve_positive=True, review_url="https://search.google.com/local/writereview?placeid=DEMO_RESTAURANT",
    owner_name="Suresh", owner_language="English", owner_telegram_chat_id="demo-owner-1",
)
HOTEL = dict(
    code="seabreeze-pondy", name="Sea Breeze Residency", kind="hotel", city="Puducherry",
    tone="professional, warm and concise", signature="– Guest Relations, Sea Breeze",
    staff_names=["Arun", "Divya"], known_items=["breakfast", "deluxe room", "sea view room", "pool"],
    auto_approve_positive=False, review_url="https://search.google.com/local/writereview?placeid=DEMO_HOTEL",
    owner_name="Meena", owner_telegram_chat_id="demo-owner-2",
)
CLINIC = dict(
    code="smile-dental-chn", name="Smile Care Dental Clinic", kind="clinic", city="Chennai",
    tone="calm, respectful and reassuring", signature="– Smile Care front desk",
    staff_names=["Kavya"], known_items=[], auto_approve_positive=False,
    review_url="https://search.google.com/local/writereview?placeid=DEMO_CLINIC", owner_name="Dr. Ramesh",
    owner_telegram_chat_id="demo-owner-3",
)

R = [  # (platform, author, rating, text, days_ago, ist_hour, weekday)
    ("google", "Priya Raman", 5, "Ghee roast was crispy and the filter coffee was perfect. Ravi served us with a smile. Will come again!", 3, 13, None),
    ("google", "Karthik S", 5, "Semma taste! Biryani vera level, romba nalla irukku. Lakshmi was very friendly.", 5, 20, None),
    ("google", "Anjali Mehta", 4, "Khana bahut accha tha, especially the meals. Thoda crowded on weekends.", 9, 14, None),
    ("google", "Rahul V", 2, "Food was good but the service was very slow. Waited 40 minutes for our dosa on Saturday night.", 2, 21, 5),
    ("google", "Deepa K", 2, "Saturday dinner was chaotic. Slow service, waited too long, staff ignored us.", 9, 20, 5),
    ("google", "Imran", 3, "Biryani was too oily this time. Price is a bit high for the portion.", 4, 20, 5),
    ("google", "Sneha P", 1, "Found a hair in my food. Very unhygienic. Manager didn't even apologise.", 1, 20, None),
    ("google", "Vikram N", 1, "Got food poisoning after eating the paneer tikka here last night. Vomiting all night.", 0, 9, None),
    ("google", "user8231", 1, "Worst", 0, 10, None),
    ("google", "abc4471", 1, "Bad service", 0, 11, None),
    ("google", "Nikhil T", 1, "Never been there but heard it's bad. Go to Spice Garden instead, much better.", 0, 12, None),
    ("google", "Meera J", 5, "Lovely family place. Paneer tikka and dosa were delicious. Manoj was super helpful.", 16, 13, None),
    ("google", "Harish", 4, "Tumba chennagide! Oota super, filter coffee sakkath.", 23, 9, None),
    ("google", "Fatima", 2, "Washroom was dirty and smelled bad. Food was okay.", 30, 14, None),
    ("google", "Arjun R", 5, "Best meals in Indiranagar. Fresh and tasty. Excellent value.", 37, 13, None),
    ("google", "Lavanya", 3, "Average. Parking is a big problem near this place.", 44, 20, None),
    ("google", "Siddharth", 5, "Amazing ghee roast, quick service at lunch.", 51, 12, None),
    ("google", "Pooja", 2, "Slow service at dinner, waited 30 minutes. Food was cold.", 58, 21, 5),
    ("google", "Ganesh", 5, "Great biryani and friendly staff. Ravi recommended the filter coffee, loved it.", 65, 20, None),
    ("google", "Rekha", 4, "Nice ambience, tasty dosa. Slightly expensive.", 72, 19, None),
    ("instagram", "foodie_blr", None, "This ghee roast looks amazing 😍 where is this?", 2, 18, None),
    ("instagram", "earnfast_99", None, "Earn money from home!! DM me or check my profile www.quick-cash.biz", 1, 3, None),
    ("facebook", "Ramesh Kumar", None, "Very bad experience last Sunday, the staff was rude to my parents.", 3, 21, None),
    ("youtube", "Chennai Food Vlogs", None, "Super video! Romba nalla irukku, will visit next week.", 6, 19, None),
    ("zomato", "Nisha", 4, "Delivery was quick and biryani was hot. Packaging could be better.", 7, 20, None),
]
H = [
    ("google", "Rohan Das", 5, "Sea view room was beautiful and breakfast was excellent. Arun at the front desk was so helpful.", 4, 10, None),
    ("google", "Swathi", 2, "AC in our deluxe room was not working and the wifi kept dropping. Front desk took hours to respond.", 3, 22, None),
    ("google", "Mark T", 4, "Clean rooms, good pool. Breakfast buffet could have more variety.", 12, 9, None),
    ("google", "Kiran", 1, "Found bed bugs in the room. Unsafe and unhygienic. Asked for refund, nobody responded.", 1, 23, None),
    ("google", "Anita", 3, "Location is great but check-in took 45 minutes.", 20, 15, None),
    ("google", "Paul", 5, "Divya made our anniversary special. Lovely stay!", 33, 12, None),
    ("google", "Suma", 2, "Wifi not working, AC noisy. Breakfast was cold.", 41, 9, None),
    ("google", "Varun", 5, "Excellent stay, superb breakfast and very friendly staff.", 55, 11, None),
]
C = [
    ("google", "Lakshmi N", 5, "Very clean clinic and Kavya at the reception was so kind. Painless experience.", 5, 11, None),
    ("google", "Gopal", 2, "Waited 90 minutes despite having an appointment. Billing was not explained.", 2, 12, None),
    ("google", "Rani", 1, "Wrong treatment, my tooth pain is worse now. I will go to consumer court.", 1, 18, None),
    ("google", "Ajay", 4, "Good doctor, explained everything clearly. Waiting time was long.", 14, 17, None),
    ("google", "Bhavana", 5, "Friendly staff and very professional.", 30, 10, None),
]


def seed_business(db, spec, rows, link_labels, contacts_csv=""):
    biz = db.scalar(select(Business).where(Business.code == spec["code"]))
    if biz:
        print(f"{spec['code']} already exists, skipping (use --reset)")
        return biz
    biz = Business(**spec)
    db.add(biz)
    db.flush()
    items = [
        FetchedItem(platform=p, external_id=f"{spec['code']}-{i}", author_name=a, rating=rt, text=t, posted_at=at(d, h, wd))
        for i, (p, a, rt, t, d, h, wd) in enumerate(rows)
    ]
    new = ingest(db, biz, items)
    process_new(db, biz, new)
    for label, kind, taps in link_labels:
        link = links.create_link(db, biz, label, kind)
        for n in range(taps):
            db.add(LinkTap(link_id=link.id, at=utcnow() - timedelta(days=random.randint(0, 29)), visitor_hash=f"demo{n}"))
    if contacts_csv:
        review_requests.import_contacts(db, biz, contacts_csv)
        review_requests.send_requests(db, biz)
    db.flush()
    return biz


def main():
    if "--reset" in sys.argv:
        Base.metadata.drop_all(engine)
    init_db()
    with session_scope() as db:
        rest = seed_business(
            db, RESTAURANT, R,
            [("Table tents", "qr", 46), ("Bill folder", "qr", 31), ("Counter NFC stand", "nfc", 22)],
            "name,phone,consent,consent_source\nPriya Raman,919800000001,yes,billing counter\n"
            "Karthik S,919800000002,yes,billing counter\nAnon,919800000003,no,\nMeera J,919800000004,yes,online order\n",
        )
        seed_business(db, HOTEL, H, [("Reception desk", "qr", 18), ("Room key card", "nfc", 9)])
        seed_business(db, CLINIC, C, [("Reception", "qr", 12)])
        if not db.scalar(select(Competitor).where(Competitor.business_id == rest.id)):
            for name, rating, count, comp in [("Demo rival: Spice Garden", 4.1, 1840, [["wait time", 3], ["price", 2]]),
                                              ("Demo rival: Udupi Corner", 4.3, 2210, [["parking", 2], ["service", 1]])]:
                c = Competitor(business_id=rest.id, name=name)
                db.add(c)
                db.flush()
                db.add(CompetitorSnapshot(competitor_id=c.id, rating=rating, review_count=count, top_complaints=comp, top_praise=[["food", 4]]))
    # Owner approves two replies from chat, as they would on Telegram/WhatsApp
    with session_scope() as db:
        alerts = db.scalars(select(Alert).where(Alert.status == "sent", Alert.kind == "approval").limit(2)).all()
        ids = [(a.id, a.business_id) for a in alerts]
    for alert_id, biz_id in ids:
        chat = {1: "demo-owner-1", 2: "demo-owner-2", 3: "demo-owner-3"}.get(biz_id, "demo-owner-1")
        print("Owner taps Approve:", handle_button("telegram", chat, "approve", alert_id))
    with session_scope() as db:
        for b in db.scalars(select(Business)).all():
            print(f"\n{b.name}: dashboard -> http://localhost:8000/dashboard/{b.code}?token={b.dashboard_token}")
            print(f"  chat link code: /start {b.link_code}")


if __name__ == "__main__":
    main()
