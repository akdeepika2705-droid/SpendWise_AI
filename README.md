
# SpendWise AI

An AI-powered personal finance command center that helps users track spending, avoid impulse purchases, monitor target prices, plan realistic savings goals, discover budget-friendly trips, and build daily saving habits — built with **Flask**, **SQLite**, and **Sarvam AI**.

**Live Demo:** https://spendwise-ai-1hwd.onrender.com  
**Repository:** https://github.com/akdeepika2705-droid/SpendWise_AI

> *Note: Hosted on Render Free tier ($0/month). The service sleeps after ~15 minutes of inactivity (first request wakes up in ~30–60s), and SQLite storage resets on redeploy/restart.*

---

## Key Features

- **User Authentication & Multi-User Isolation** — Secure registration, login, password reset token flow, `pbkdf2:sha256` password hashing, and strict per-user data isolation across every endpoint.
- **Interactive 7-Slide Onboarding Tour & Help Center** — Automatic first-login walkthrough (persisted per user in SQLite), permanent searchable **15-topic** Help Center (`?` in header), **Restart Walkthrough** option, and **14** contextual `?` help popovers beside key headings.
- **Financial Overview** — Separates actual **Cash Balance** (`Income − Expenses`) from **Spendable Buffer** (after reserving your monthly savings commitment) so savings are never double-counted. Includes a non-deducting Watchlist Reference strip.
- **Gamified Savings** — XP levels (250 XP/level), real-activity badges, monthly savings goal progress, and consecutive-day streaks tracked separately from money saved.
- **AI Forecast & Spending Analysis** — Actual vs. projected month-end spend/balance charts alongside full category breakdowns (rupee amounts and percentages) with All / Essential / Discretionary filters.
- **Quick Add & Voice Expense** — Manual ledger entry plus voice-to-expense recording with transcript review, editable amount/category, and user confirmation before saving (`Saaras v4`).
- **Scan & Understand + Bill Reminders** — Upload receipts, bills, PDFs, images, CSV, or TXT files (`.png`, `.jpg`, `.jpeg`, `.webp`, `.pdf`, `.csv`, `.txt`). Uses **Sarvam Vision** with `pypdf` text extraction fallback, duplicate-import protection, and recurring bill detection.
- **Before You Buy – Purchase Evaluator** — Evaluates planned purchases against spendable buffer, savings commitment, active savings goals, and watchlist target status (`Sarvam Prism` / `105B`), returning Wait / Buy Now / Avoid probabilities and reasoning.
- **AI Savings Coach** — Generates personalized recommendations from your live Monthly Context Snapshot plus tracked watchlist items (`Sarvam 105B`).
- **AI Smart Buying Season Advisor** — Analyzes Indian seasonal demand for big-ticket items (AC, laptop, appliances, etc.), recommends the ideal buying period, shares tips, and suggests target prices (`Sarvam 105B`).
- **Smart Trip Finder** — Suggests budget-matched international destinations with estimated flight, hotel, food, transport, and activity breakdowns, Budget Stretch Advisor, **Make This My Savings Goal**, and **Bulbul V4 Flash** multilingual voice playback (**English**, **Tamil**, **Hindi**).
- **Goal-Based Savings Planner** — Multi-goal tracker with exact Python daily/weekly/monthly cash-flow math, cumulative Daily Challenge sync without double-counting, and `Sarvam Prism` strategy comparison.
- **Price Drop Watchlist** — Track planned purchases from Amazon, Flipkart, Myntra, and other shopping sites with URL validation, platform detection, **Chart.js** price-history charts, deduplicated alerts (**Target Price Reached**, **Price Drop ≥ 5%**, **Price Increase**), filters/sorting, header unread badge, alerts drawer, and direct links to **Before You Buy** and **AI Savings Coach**. *(Uses honest Manual Tracking Mode by default; supports an optional pluggable `PRICE_PROVIDER_*` API — zero scraping or fake live prices.)*
- **Daily Savings Challenge & Reminder Alarm** — Customizable reminder time, starting amount (default ₹50), and daily increment (default ₹50/day) with browser notifications, test alarm chime, one-save-per-day enforcement, goal syncing, enable/disable toggle, and reset confirmation.
- **11-Language Support** — Switch insights and AI outputs across 11 Indian languages (`Mayura v1` with `₹`, date, and `%` preservation).

---

## Sarvam AI Stack

| Capability | Sarvam Model / Product | Used In |
| :--- | :--- | :--- |
| Reasoning & Financial Advice | `sarvam-105b` | AI Savings Coach, Buying Season Advisor, Smart Trip Finder |
| Decision Evaluation | Sarvam Prism (`sarvam-105b`) | Before You Buy Evaluator, Goal-Based Savings Planner |
| Document & Receipt Extraction | Sarvam Vision (`doc_ai`) | Scan & Understand |
| Speech-to-Text (STT) | `saaras:v4` | Voice Expense |
| Translation (11 Languages) | `mayura:v1` | Language Selector & AI Output Translation |
| Text-to-Speech (TTS) | `bulbul:v4-flash` | Smart Trip Finder Listen (English, Tamil, Hindi) |

> When a live Sarvam API call is unavailable, features degrade gracefully and clearly display a **Local fallback** badge.

---

## Tech Stack

- **Backend:** Python 3.10, Flask 3.0.3, Werkzeug, SQLite, Gunicorn
- **Frontend:** HTML5, CSS3 (pastel lavender fintech design), JavaScript, Bootstrap 5, Bootstrap Icons, Chart.js
- **AI & Document Parsing:** `sarvamai`, `requests`, `pypdf`
- **Deployment:** Render (`render.yaml`, `Procfile`, `runtime.txt`)

---

## Project Structure

```text
SpendWise_AI/
├── app.py                      # Main Flask app, routes, auth, security headers & DB migrations
├── buying_season_advisor.py    # AI Smart Buying Season Advisor (Sarvam 105B)
├── document_analyzer.py        # Receipt/PDF scanning (Sarvam Vision + pypdf fallback)
├── goal_planner.py             # Goal-Based Savings Planner (Python math + Sarvam Prism)
├── price_watchlist.py          # Price Drop Watchlist, history, alerts & provider adapter
├── prism_evaluator.py          # Financial context & Before You Buy evaluator
├── sarvam_translator.py        # 11-language translation (Mayura v1)
├── savings_coach.py            # AI Savings Coach (Sarvam 105B)
├── savings_reminder.py         # Daily Savings Challenge & reminder alarm logic
├── trip_finder.py              # Smart Trip Finder (105B) & voice TTS (Bulbul V4 Flash)
├── voice_expense.py            # Voice Expense STT & parsing (Saaras v4)
├── templates/                  # Jinja2 HTML templates (dashboard, auth pages)
├── static/
│   ├── css/                    # Design system, onboarding/Help Center & Watchlist styles
│   ├── js/                     # Onboarding tour, Help Center & Watchlist logic
│   └── img/                    # App assets (fox_mascot.jpg)
├── requirements.txt            # Python dependencies
├── Procfile                    # Production Gunicorn start command
├── render.yaml                 # Render Free tier blueprint
├── runtime.txt                 # Python version pin (3.10.11)
└── .env.example                # Environment variable template (no real secrets)
```

---

## Run Locally

### 1. Clone the repository
```bash
git clone https://github.com/akdeepika2705-droid/SpendWise_AI.git
cd SpendWise_AI
```

### 2. Create a virtual environment and install dependencies
```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Configure environment variables
Copy `.env.example` to `.env` and fill in your own keys (**never commit `.env`**):

| Variable | Description |
| :--- | :--- |
| `SECRET_KEY` | Long random Flask secret key |
| `SARVAM_API_KEY` | Your Sarvam AI API key |
| `SARVAM_PRISM_URL` | `https://api.sarvam.ai/v1/chat/completions` |
| `SARVAM_PRISM_MODEL` | `sarvam-105b` |
| `SARVAM_PRISM_ENABLED` | `true` |
| `SARVAM_VISION_ENABLED` | `true` |
| `SARVAM_VISION_MODEL` | `sarvam-vision` |
| `SARVAM_VISION_TIMEOUT_SEC` | `25` |
| `DATABASE_PATH` | Optional custom SQLite path (defaults to `./spendwise_ai.db`) |
| `SESSION_COOKIE_SECURE` | `false` for local HTTP, `true` for HTTPS production |
| `FLASK_DEBUG` | `0` in production, `1` for local debug |
| `PRICE_PROVIDER_NAME` | Optional Watchlist price API name *(leave blank for Manual Mode)* |
| `PRICE_PROVIDER_URL` | Optional JSON endpoint accepting `?url=<product_url>` |
| `PRICE_PROVIDER_API_KEY` | Optional Watchlist API key *(keep secret)* |
| `PRICE_PROVIDER_HEADER` | Optional API key header (default `X-API-Key`) |
| `PRICE_PROVIDER_TIMEOUT_SEC` | Optional timeout in seconds (default `15`) |

### 4. Start the app
```bash
python app.py
```
Open http://127.0.0.1:5000 in your browser. Database tables and safe migrations initialize automatically on first request.

---

## Deployment (Render)

Configured with `render.yaml`, `Procfile`, and `runtime.txt` for **Render Free**:
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
- **Health Check Path:** `/health`

> To persist SQLite data across redeploys on a paid plan, attach a persistent disk (e.g., `/var/data`) and set `DATABASE_PATH=/var/data/spendwise_ai.db`.

---

## Security & Disclaimers

- `.env`, `*.db`, `uploads/*`, `.venv/`, and cache files are excluded via `.gitignore`.
- All SQLite queries are parameterized; passwords use `pbkdf2:sha256`; numeric inputs enforce `math.isfinite()` bounds; HTTP responses include `X-Content-Type-Options`, `X-Frame-Options`, and `Referrer-Policy` headers.
- Session cookies use `HttpOnly`, `SameSite=Lax`, and `Secure` (over HTTPS), with a 16 MB upload cap and clean JSON error handlers on `/api/*`.
- No API keys or real user data are stored in this repository.
- Travel prices and buying season target prices are AI-generated estimates — not guaranteed live quotes. Watchlist direct shopping-site scraping is disabled to respect site terms.

---

## License

Built for hackathon & educational demonstration purposes.
````
