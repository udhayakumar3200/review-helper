# Review Reply Helper

A done-for-you AI service for restaurants, hotels and clinics. It reads Google reviews and Instagram, Facebook and YouTube comments, drafts polite replies in the customer's language, and sends unhappy or urgent ones to the owner on WhatsApp or Telegram for approval. It also asks customers for reviews, tells owners what to fix, and tracks competitors.

It runs on a free stack. With no API keys at all it runs in **demo mode**, using rule-based AI and printing messages to the console.

## Quick start (demo, 2 minutes)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m scripts.seed_demo --reset                     # 3 demo businesses with real-looking reviews
uvicorn app.main:app --reload
```

Open the dashboard link the seed script prints. The admin API docs are at http://localhost:8000/docs (header `X-Admin-Token: change-me`).

Run the tests with `pytest -q`.

## What's built

| Feature | Where in the code |
| --- | --- |
| Language detection, including Tanglish, Hinglish and Kanglish, plus Tamil, Kannada, Hindi, Telugu and Malayalam scripts | `app/ai/language.py` |
| Sentiment, themes, dishes or items, staff mentions, spam | `app/ai/analysis.py` |
| Crisis alert (food poisoning, hygiene, medical harm, legal threat, fraud, safety) | `app/ai/safety.py` |
| Reply drafts in the business's voice and the reviewer's language | `app/ai/replies.py` |
| Clinic-safe replies (never confirms someone is a patient); no incentives; banned phrases | `app/ai/safety.py` |
| Routing: happy replies auto-approve (if the client allows it); unhappy, unsure or urgent ones go to the owner | `app/services/processing.py` |
| Owner approval on Telegram or WhatsApp: Approve, Edit or Skip, edits by text or **voice note** in any language | `app/services/owner_chat.py`, `app/messaging/` |
| "Ask your reviews": the owner asks questions in chat | `app/ai/insights.py` |
| Weekly fix list (issue, day and time slot, action), item insights, staff praise, monthly report card | `app/ai/insights.py` |
| Fake and attack review flags, plus removal request text | `app/ai/fake_detect.py` |
| Unhappy-customer recovery: call-back reminder, then a check on whether the rating changed | `app/services/processing.py`, `jobs.py` |
| Review requests: tracked short links, QR codes, NFC links, consented WhatsApp asks with no gating | `app/services/links.py`, `review_requests.py` |
| Competitor watch (Google Places) | `app/services/competitors.py` |
| 5★ reviews turned into Instagram image cards (owner approves) | `app/services/cards.py` |
| Festival-hours and profile reminders | `app/services/reminders.py` |
| Connectors: Google Business Profile, Facebook, Instagram, YouTube, CSV or manual (Zomato, Practo and others) | `app/connectors/` |
| Client dashboard with charts and approve/rewrite buttons | `app/routers/dashboard.py`, `app/templates/` |
| Scheduler: polling, daily digest, weekly fix list, reports and more | `app/services/jobs.py` |

## Rules the code enforces

- **No review gating.** Every QR code, NFC tap and request link sends everyone to the same Google review page, and there is no "rate us first" screen. Review requests have no satisfaction filter.
- **No incentives.** Replies that offer refunds, discounts or freebies are flagged for the owner.
- **Review requests need consent.** Requests go only to contacts with recorded consent who haven't opted out, at most once every 30 days. A customer can reply STOP to opt out.
- **Clinics:** replies never mention visits, treatments or doctors, and review cards are never made from clinic reviews.
- **Nothing negative is posted without the owner.**

## Going live, step by step (free stack)

1. **Server:** an Oracle Cloud Always Free VM. Install Python 3.11+, clone this repo and copy `.env.example` to `.env`. Run `python -m scripts.gen_key` and put the result in `SECRET_KEY`. Run the app as a service, as shown below.
2. **Domain:** point a domain such as `go.yourbrand.in` at the VM and set `PUBLIC_BASE_URL`. Use Caddy for free HTTPS.
3. **AI:** set `LLM_PROVIDER=gemini` with a free key from Google AI Studio for testing. The free tier has low limits and may use your data, so switch to a paid key (it's cheap) before real client data flows. If the LLM fails, the app falls back to its rules automatically.
4. **Owner chat:**
   - **Telegram (free):** create a bot with @BotFather and set `NOTIFIER=telegram` and `TELEGRAM_BOT_TOKEN`. The owner sends `/start <link_code>` to the bot. The link code is on the dashboard.
   - **WhatsApp:** create a WhatsApp Cloud API app in Meta. Set `NOTIFIER=whatsapp`, the token, the phone number ID, and the webhook `https://your-domain/webhooks/whatsapp`. Submit a **utility** template for alerts with 4 body variables (business, rating, review, suggested reply) and quick replies "Approve", "Edit" and "Skip", then set `WHATSAPP_ALERT_TEMPLATE`. Messages are billed per message.
5. **Voice notes:** `pip install faster-whisper`. It runs on the VM's CPU for free.
6. **Google reviews:** request Google Business Profile API access for your Google Cloud project and create an OAuth client. Store each client's refresh token, account ID and location ID with `PUT /api/businesses/{code}/credentials`.
7. **Instagram and Facebook:** create a Meta app and get the comment permissions through app review. Store `facebook_page_id`, `facebook_page_token`, `instagram_user_id` and `instagram_username`. Set the webhook `https://your-domain/webhooks/meta` so new comments are picked up instantly.
8. **YouTube:** use the same Google OAuth client. Store `youtube_refresh_token` and `youtube_channel_id`.
9. **Zomato, Swiggy, Practo and others (no public API):** upload a CSV with `POST /api/businesses/{code}/reviews/import-csv` (example in `samples/reviews.csv`). Replies come back to the owner ready to paste.
10. **Review requests:** `POST /api/businesses/{code}/links` gives a short link and QR code. Write the same link onto NFC stands with the free NFC Tools app. Upload consented contacts (`samples/contacts.csv`), then call `POST .../review-requests/send`.
11. **Competitors:** add them with Google place IDs, and set `PLACES_API_KEY`. This needs a billing account, though there's a monthly free allowance.
12. **Festivals:** add each year's festival dates to `data/festivals.csv`. Diwali, Pongal and Onam move every year.

### Run as a service (Linux)

```ini
# /etc/systemd/system/review-helper.service
[Unit]
Description=Review Reply Helper
After=network.target
[Service]
WorkingDirectory=/home/ubuntu/review-helper
ExecStart=/home/ubuntu/review-helper/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
[Install]
WantedBy=multi-user.target
```

Run it with a single worker. The scheduler runs inside the app.

## Onboarding a client (API)

```bash
H="X-Admin-Token: change-me"
curl -X POST localhost:8000/api/businesses -H "$H" -H "Content-Type: application/json" -d '{
  "code":"annapoorna-blr","name":"Annapoorna Kitchen","kind":"restaurant","city":"Bengaluru",
  "tone":"warm and homely","signature":"– Team Annapoorna","staff_names":["Ravi","Lakshmi"],
  "known_items":["biryani","ghee roast","filter coffee"],"auto_approve_positive":true,
  "review_url":"https://search.google.com/local/writereview?placeid=YOUR_PLACE_ID"}'
curl -X POST localhost:8000/api/businesses/annapoorna-blr/links -H "$H" -H "Content-Type: application/json" -d '{"label":"Table tents"}'
curl -X POST localhost:8000/api/jobs/weekly_fix_list/run -H "$H"     # run any job by hand
```

Owner chat commands: `fix`, `card`, `staff`, `report`, `pending`, `approve 12`, or any question as text or a voice note.

## Not built yet (on purpose)

- **Daily voice summary (text-to-speech):** the job is easy to add once you pick a TTS provider. It's left out to keep the stack free.
- **Phone-call alerts for crises:** these need a paid voice API. Crisis alerts are sent as urgent chat messages instead.
- **Multi-user login on the dashboard:** each client gets a secret dashboard link instead.

## Project layout

```
app/
  ai/           language, analysis, replies, safety, insights, fake detection, voice
  connectors/   google_business, meta (IG + FB), youtube, places, manual (CSV)
  messaging/    console, telegram, whatsapp
  services/     processing, owner_chat, links, review_requests, competitors, cards, reminders, jobs
  routers/      api (admin), public (links, QR, cards), webhooks, dashboard
  templates/    dashboard.html
  static/       chart.js (bundled, MIT licence)
scripts/        seed_demo.py, gen_key.py
samples/        reviews.csv, contacts.csv
tests/          pytest suite
```
