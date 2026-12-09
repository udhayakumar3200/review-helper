"""Scheduled jobs (APScheduler, runs inside the app: no Redis needed to start)."""
import logging
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import func, select

from app.ai import insights
from app.config import get_settings
from app.db import session_scope
from app.messaging import get_notifier
from app.models import Business, RecoveryTask, Review, utcnow
from app.services import cards, competitors, reminders
from app.services.processing import sync_business

log = logging.getLogger(__name__)


def _each_business(fn):
    def run():
        with session_scope() as db:
            for biz in db.scalars(select(Business)).all():
                try:
                    fn(db, biz)
                except Exception:
                    log.exception("Job %s failed for %s", fn.__name__, biz.code)

    run.__name__ = fn.__name__
    return run


def poll(db, biz):
    sync_business(db, biz)


def daily_digest(db, biz):
    since = utcnow() - timedelta(days=1)
    auto = db.scalars(select(Review).where(Review.business_id == biz.id, Review.reply_source == "auto", Review.replied_at >= since)).all()
    pending = db.scalar(select(func.count(Review.id)).where(Review.business_id == biz.id, Review.status == "pending_approval"))
    new = db.scalar(select(func.count(Review.id)).where(Review.business_id == biz.id, Review.posted_at >= since))
    if not (auto or pending or new):
        return
    lines = [f"Today at {biz.name}: {new} new reviews/comments."]
    if auto:
        lines.append(f"{len(auto)} happy ones were answered automatically:")
        lines += [f"• {r.author_name}: {r.final_reply[:80]}" for r in auto[:10]]
    if pending:
        lines.append(f"{pending} still waiting for you. Send 'pending' to see them.")
    get_notifier().send_text(biz, "\n".join(lines))


def recovery_reminders(db, biz):
    due = db.scalars(
        select(RecoveryTask).where(RecoveryTask.business_id == biz.id, RecoveryTask.status == "open", RecoveryTask.due_at <= utcnow(), RecoveryTask.reminded_at.is_(None))
    ).all()
    for t in due:
        r = db.get(Review, t.review_id)
        get_notifier().send_text(
            biz,
            f"Reminder: call back {r.author_name or 'the customer'} about their {r.rating or ''}★ review "
            f"(\"{r.text[:100]}\").\nTip: listen first, apologise for the experience, explain what you changed. "
            "Don't ask them to change the review or offer anything for it.",
        )
        t.reminded_at = utcnow()


def weekly_fix_list(db, biz):
    get_notifier().send_text(biz, insights.format_fix_list(biz, insights.fix_list(db, biz)))


def weekly_staff_praise(db, biz):
    praise = insights.staff_praise(db, biz)
    if praise:
        msg = "Staff shout-outs from customers this week (share with your team!):\n" + "\n".join(
            f"⭐ {p['name']} ({p['count']}x): \"{p['quotes'][0][:100]}\"" for p in praise
        )
        get_notifier().send_text(biz, msg)


def monthly_report(db, biz):
    get_notifier().send_text(biz, insights.format_report(biz, insights.report_card(db, biz)))


def weekly_competitors(db, biz):
    rows = competitors.snapshot(db, biz)
    if rows:
        get_notifier().send_text(biz, competitors.format_watch(biz, rows, insights.report_card(db, biz)["avg_rating"]))


def weekly_cards(db, biz):
    cards.propose_cards(db, biz)


def daily_reminders(db, biz):
    from datetime import date

    msg = reminders.festival_message(biz, date.today())
    if msg:
        get_notifier().send_text(biz, msg)


JOBS = {
    "poll": _each_business(poll),
    "daily_digest": _each_business(daily_digest),
    "recovery_reminders": _each_business(recovery_reminders),
    "weekly_fix_list": _each_business(weekly_fix_list),
    "weekly_staff_praise": _each_business(weekly_staff_praise),
    "monthly_report": _each_business(monthly_report),
    "weekly_competitors": _each_business(weekly_competitors),
    "weekly_cards": _each_business(weekly_cards),
    "daily_reminders": _each_business(daily_reminders),
}


def start_scheduler() -> BackgroundScheduler:
    s = get_settings()
    sched = BackgroundScheduler(timezone=s.timezone)
    sched.add_job(JOBS["poll"], "interval", minutes=s.poll_minutes, id="poll", max_instances=1, coalesce=True)
    sched.add_job(JOBS["recovery_reminders"], "interval", hours=1, id="recovery_reminders")
    sched.add_job(JOBS["daily_digest"], "cron", hour=21, minute=0, id="daily_digest")
    sched.add_job(JOBS["daily_reminders"], "cron", hour=10, minute=0, id="daily_reminders")
    sched.add_job(JOBS["weekly_fix_list"], "cron", day_of_week="mon", hour=9, minute=0, id="weekly_fix_list")
    sched.add_job(JOBS["weekly_cards"], "cron", day_of_week="wed", hour=11, minute=0, id="weekly_cards")
    sched.add_job(JOBS["weekly_staff_praise"], "cron", day_of_week="fri", hour=18, minute=0, id="weekly_staff_praise")
    sched.add_job(JOBS["weekly_competitors"], "cron", day_of_week="sun", hour=10, minute=0, id="weekly_competitors")
    sched.add_job(JOBS["monthly_report"], "cron", day=1, hour=10, minute=0, id="monthly_report")
    sched.start()
    log.info("Scheduler started with %d jobs", len(sched.get_jobs()))
    return sched
