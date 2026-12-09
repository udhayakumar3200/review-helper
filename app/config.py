"""App settings, read from environment variables or a .env file."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # General
    app_name: str = "Review Reply Helper"
    public_base_url: str = "http://localhost:8000"  # used for short links, QR codes, image URLs
    admin_token: str = "change-me"  # header X-Admin-Token for the admin API
    secret_key: str = ""  # Fernet key for encrypting client tokens; generate with scripts/gen_key.py
    timezone: str = "Asia/Kolkata"

    # Database: SQLite by default (free, no setup); set a Postgres URL for Supabase
    database_url: str = "sqlite:///./review_helper.db"

    # LLM: mock (no key, rule-based), gemini, or openai (any OpenAI-compatible API: OpenAI, Groq, OpenRouter, Ollama)
    llm_provider: str = "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Voice notes: faster-whisper runs locally for free
    whisper_model: str = "small"

    # Owner messaging: console (prints), telegram (free), whatsapp (Cloud API)
    notifier: str = "console"
    telegram_bot_token: str = ""
    telegram_mode: str = "polling"  # polling works on a laptop with no public URL; webhook for servers
    telegram_webhook_secret: str = "tg-secret"
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "wa-verify"
    whatsapp_alert_template: str = ""  # approved utility template name, needed outside the 24h window
    whatsapp_template_lang: str = "en"
    whatsapp_review_request_template: str = ""  # approved template for review requests (likely marketing)

    # Meta (Instagram + Facebook)
    graph_version: str = "v23.0"
    meta_app_secret: str = ""
    meta_verify_token: str = "meta-verify"

    # Google (Business Profile + YouTube share one OAuth client)
    google_client_id: str = ""
    google_client_secret: str = ""
    places_api_key: str = ""  # competitor watch

    # Scheduler
    enable_scheduler: bool = True
    poll_minutes: int = 15


@lru_cache
def get_settings() -> Settings:
    return Settings()
