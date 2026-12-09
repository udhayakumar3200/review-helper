"""Review Reply Helper: FastAPI app. Run with: uvicorn app.main:app --reload"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import init_db
from app.routers import api, dashboard, public, webhooks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("review-helper")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    init_db()
    sched = None
    if s.enable_scheduler:
        from app.services.jobs import start_scheduler

        sched = start_scheduler()
    if s.notifier == "telegram" and s.telegram_bot_token and s.telegram_mode == "polling":
        from app.messaging.telegram import start_polling

        start_polling()
    log.info("LLM: %s | owner messaging: %s | database: %s", s.llm_provider, s.notifier, s.database_url.split("://")[0])
    yield
    if sched:
        sched.shutdown(wait=False)


app = FastAPI(title="Review Reply Helper", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(api.router)
app.include_router(public.router)
app.include_router(webhooks.router)
app.include_router(dashboard.router)


@app.get("/", response_class=HTMLResponse)
def home():
    return "<h3>Review Reply Helper is running.</h3><p>Admin API docs: <a href='/docs'>/docs</a></p>"


@app.get("/health")
def health():
    return {"ok": True}
