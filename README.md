
# SpendWise AI

An AI-powered personal finance command center that helps users track spending, avoid impulse purchases, plan realistic savings goals, discover budget-friendly trips, and build daily saving habits — built with **Flask**, **SQLite**, and **Sarvam AI**.

**Live Demo:** https://spendwise-ai-1hwd.onrender.com  
**Repository:** https://github.com/akdeepika2705-droid/SpendWise_AI

> *Note: Hosted on Render Free tier ($0/month). The service sleeps after ~15 minutes of inactivity (first request wakes up in ~30–60s), and SQLite storage resets on redeploy/restart.*

---

## Key Features

- **User Authentication & Multi-User Isolation** — Secure signup, login, password reset flow, hashed passwords, and per-user data isolation.
- **Interactive 7-Slide Onboarding Tour & Help Center** — Automatic walkthrough on first login (persisted per user in SQLite), searchable 14-topic Help Center (`?` in header), **Restart Walkthrough** option, and 13 contextual `?` help popovers across key cards.
- **Financial Overview** — Clearly separates actual **Cash Balance** (`Income − Expenses`) from **Spendable Buffer** (after reserving your monthly savings commitment) so savings are never double-counted.
- **Gamified Savings** — XP levels (250 XP/level), activity-based badges, monthly savings goal progress, and streaks tracked separately from total money saved.
- **AI Forecast & Spending Analysis** — Actual vs. projected month-end spend/balance charts alongside full category breakdowns (rupee amounts and percentages) with All / Essential / Discretionary filters.
- **Quick Add & Voice Expense** — Manual ledger entry plus voice-to-expense recording with transcript review, editable amount/category, and user confirmation before saving (`Saaras v4`).
- **Scan & Understand + Bill Reminders** — Upload receipts, bills, PDFs, images, CSV, or TXT files (`.png`, `.jpg`, `.jpeg`, `.webp`, `.pdf`, `.csv`, `.txt`). Uses **Sarvam Vision** with `pypdf` text extraction fallback, duplicate-import protection, and automatic recurring bill detection.
- **Before You Buy – Purchase Evaluator** — Evaluates planned purchases against your actual spendable buffer and savings goal, returning Wait / Buy Now / Avoid probabilities, reasoning, timestamp, and engine source (`Sarvam Prism` / `105B`).
- **AI Savings Coach** — Generates personalized, actionable recommendations from your live Monthly Context Snapshot with transparent savings estimates (`Sarvam 105B`).
- **AI Smart Buying Season Advisor** — Analyzes seasonal demand in India for big-ticket items (AC, laptop, appliances, etc.), recommends the ideal buying period, shares practical tips, and suggests a target price (`Sarvam 105B`).
- **Smart Trip Finder** — Recommends budget-matched international destinations with estimated flight, hotel, food, transport, and activity breakdowns, Budget Stretch Advisor, one-click **Make This My Savings Goal**, and **Bulbul V4 Flash** multilingual voice read-aloud (**English**, **Tamil**, **Hindi**).
- **Goal-Based Savings Planner** — Multi-goal tracker with exact Python daily/weekly/monthly cash-flow math, cumulative Daily Challenge sync without double-counting, and `Sarvam Prism` strategy comparison.
- **Daily Savings Challenge & Reminder Alarm** — Customizable daily reminder time, starting amount (default ₹50), and daily increment (default ₹50/day) with browser notifications, test alarm chime, one-save-per-day enforcement, enable/disable toggle, and reset confirmation.
- **11-Language Support** — Switch dashboard insights and AI outputs across 11 Indian languages (`Mayura v1` with `₹` amount preservation).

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


SpendWise_AI/
├── app.py                      # Main Flask application, routes, auth & DB migrations
├── buying_season_advisor.py    # AI Smart Buying Season Advisor (Sarvam 105B)
├── document_analyzer.py        # Receipt/PDF scanning (Sarvam Vision + pypdf fallback)
├── goal_planner.py             # Goal-Based Savings Planner (Python math + Sarvam Prism)
├── prism_evaluator.py          # Financial context & Before You Buy evaluator
├── sarvam_translator.py        # 11-language translation (Mayura)
├── savings_coach.py            # AI Savings Coach (Sarvam 105B)
├── savings_reminder.py         # Daily Savings Challenge & reminder alarm logic
├── trip_finder.py              # Smart Trip Finder (105B) & voice TTS (Bulbul V4 Flash)
├── voice_expense.py            # Voice Expense STT & parsing (Saaras v4)
├── templates/                  # Jinja2 HTML templates (dashboard, auth pages)
├── static/
│   ├── css/                    # Design system & onboarding/Help Center styles
│   ├── js/                     # Onboarding tour, Help Center & contextual help logic
│   └── img/                    # App assets (fox_mascot.jpg)
├── requirements.txt            # Python dependencies
├── Procfile                    # Production Gunicorn start command
├── render.yaml                 # Render Free tier blueprint
├── runtime.txt                 # Python version pin (3.10.11)
└── .env.example                # Environment variable template (no real secrets)

## Deployment (Render)

This repository includes `render.yaml`, `Procfile`, and `runtime.txt` configured for **Render Free**:
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
- **Health Check Path:** `/health`

> To persist SQLite data across redeploys on a paid plan, attach a persistent disk (e.g., `/var/data`) and set `DATABASE_PATH=/var/data/spendwise_ai.db`.

---

## Security & Disclaimers

- `.env`, `*.db`, `uploads/*`, `.venv/`, and cache files are excluded via `.gitignore`.
- No API keys or real user data are stored in this repository.
- Session cookies use `HttpOnly`, `SameSite=Lax`, and `Secure` (over HTTPS), with a 16 MB upload limit.
- Travel prices and buying season target prices are AI-generated estimates — not guaranteed live quotes.

---

## License

Built for hackathon & educational demonstration purposes.
````
