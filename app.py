import calendar
import datetime as dt
import json
import math
import os
import re
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import (
    Flask, flash, jsonify, redirect, render_template, request, session, url_for
)
from werkzeug.security import check_password_hash, generate_password_hash

from buying_season_advisor import advise_buying_season
from document_analyzer import allowed_document, analyze_document
from goal_planner import (
    GOAL_CATEGORIES,
    allocate_unallocated_challenge_funds,
    apply_challenge_credit_to_goal,
    contribute_to_savings_goal,
    create_savings_goal,
    delete_savings_goal,
    get_unallocated_challenge_funds,
    init_savings_goals_table,
    list_savings_goals,
    reevaluate_savings_goal,
    update_savings_goal,
)
from prism_evaluator import compute_financial_context, evaluate_purchase_with_prism
from price_watchlist import (
    add_watchlist_item,
    delete_watchlist_item,
    fetch_price_from_provider,
    get_item_history,
    get_watchlist_item,
    init_watchlist_tables,
    list_watchlist_data,
    mark_notifications_read,
    record_price_update,
    update_watchlist_item,
)
from sarvam_translator import (
    SUPPORTED_LANGUAGE_LABELS,
    translate_fields,
    translate_text,
)
from savings_coach import generate_savings_coaching
from savings_reminder import (
    get_savings_reminder,
    init_savings_reminder_table,
    mark_savings_reminder_saved_today,
    mark_savings_reminder_triggered,
    reset_savings_reminder,
    save_savings_reminder,
    set_savings_reminder_enabled,
    set_savings_reminder_linked_goal,
)
from trip_finder import (
    build_all_destinations_speech_text,
    build_destination_speech_text,
    find_trips_with_sarvam,
    synthesize_trip_voice,
)
from voice_expense import parse_expense_from_transcript, transcribe_voice_audio

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.permanent_session_lifetime = timedelta(days=30)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.getenv("SESSION_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes"}
)

# --- SQLite Configuration ---
_default_db_path = Path(__file__).resolve().parent / "spendwise_ai.db"
DB_PATH = Path(os.getenv("DATABASE_PATH", "").strip() or _default_db_path)
_db_init_lock = threading.Lock()
_db_initialized_path: Path | None = None

ALLOWED_AUDIO_EXTS = {".webm", ".wav", ".mp3", ".ogg", ".m4a", ".mp4", ".aac", ".flac"}

DISCRETIONARY_CATEGORIES = {
    "eating out",
    "unplanned shopping",
    "personal care",
    "shopping",
    "entertainment",
    "dining",
}

CANONICAL_CATEGORIES = {
    "utilities & bills": ("Utilities & Bills", "essential"),
    "utilities": ("Utilities & Bills", "essential"),
    "bills": ("Utilities & Bills", "essential"),
    "groceries": ("Groceries", "essential"),
    "rent": ("Rent", "essential"),
    "eating out": ("Eating out", "expense"),
    "food delivery": ("Eating out", "expense"),
    "unplanned shopping": ("Unplanned shopping", "expense"),
    "personal care": ("Personal care", "expense"),
}


def get_db_connection():
    db_file = Path(DB_PATH)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_file, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_db_initialized():
    global _db_initialized_path
    current_path = Path(DB_PATH)
    if _db_initialized_path == current_path and current_path.exists():
        return
    with _db_init_lock:
        if _db_initialized_path == current_path and current_path.exists():
            return
        init_db()
        _db_initialized_path = current_path


@app.before_request
def _bootstrap_db_before_request():
    if request.endpoint == "static":
        return
    ensure_db_initialized()


@app.after_request
def _set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.errorhandler(413)
def _handle_payload_too_large(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Uploaded file exceeds the 16 MB limit."}), 413
    flash("Uploaded file exceeds the 16 MB limit.", "danger")
    return redirect(url_for("dashboard"))


@app.errorhandler(404)
def _handle_not_found(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "API endpoint not found."}), 404
    return ("Page not found", 404)


@app.errorhandler(500)
def _handle_internal_error(err):
    print(f"[SpendWise 500] {type(err).__name__}: {err}")
    if request.path.startswith("/api/"):
        return jsonify({"error": "An unexpected server error occurred. Please try again."}), 500
    flash("An unexpected error occurred. Please try again.", "danger")
    return redirect(url_for("login"))


def init_db():
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                monthly_income REAL DEFAULT NULL,
                monthly_savings_goal REAL DEFAULT 5000.0,
                preferred_language TEXT NOT NULL DEFAULT 'English',
                reset_token TEXT DEFAULT NULL,
                reset_token_expiry TEXT DEFAULT NULL,
                onboarding_completed INTEGER NOT NULL DEFAULT 0,
                onboarding_completed_at TEXT DEFAULT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        user_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        if "onboarding_completed_at" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN onboarding_completed_at TEXT DEFAULT NULL"
            )
        if "onboarding_completed" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN onboarding_completed INTEGER NOT NULL DEFAULT 0"
            )
            # Existing accounts created before onboarding shipped are marked completed
            # so only newly registered users see the automatic tour; existing users can
            # still relaunch it anytime from Help Center -> Restart Walkthrough.
            conn.execute(
                """
                UPDATE users
                SET onboarding_completed = 1,
                    onboarding_completed_at = COALESCE(onboarding_completed_at, CURRENT_TIMESTAMP)
                """
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                tx_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                tx_type TEXT NOT NULL CHECK(tx_type IN ('income', 'expense', 'essential')),
                amount REAL NOT NULL,
                tx_date TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (user_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS purchase_evaluations (
                eval_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                price REAL NOT NULL,
                wait_prob REAL NOT NULL,
                buy_now_prob REAL NOT NULL,
                avoid_prob REAL NOT NULL,
                recommendation TEXT NOT NULL,
                reasoning TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'fallback',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (user_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS document_analyses (
                doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                total_spend REAL NOT NULL,
                leakage_total REAL NOT NULL,
                category_json TEXT NOT NULL,
                recurring_json TEXT NOT NULL,
                highlights_json TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'local_document_parser',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (user_id)
            )
            """
        )
        init_savings_reminder_table(conn)
        init_savings_goals_table(conn)
        init_watchlist_tables(conn)
        conn.commit()


# --- Helpers ---
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ALLOWED_LANGUAGES = set(SUPPORTED_LANGUAGE_LABELS)


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Unauthorized"}), 401
            flash("Please log in to access SpendWise AI.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function


def _current_user_language(conn: sqlite3.Connection, user_id: int) -> str:
    row = conn.execute(
        "SELECT preferred_language FROM users WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    lang = (row["preferred_language"] if row and row["preferred_language"] else "English").strip()
    return lang if lang in ALLOWED_LANGUAGES else "English"


def normalize_parsed_item(item: dict) -> dict:
    raw_title = str(item.get("title") or "").strip()
    raw_cat = str(item.get("category") or "").strip()
    tx_type = str(item.get("tx_type") or "expense").strip().lower()

    if "|" in raw_title:
        parts = [p.strip() for p in raw_title.split("|") if p.strip()]
        if parts:
            raw_title = parts[0]
        if len(parts) >= 2 and (not raw_cat or raw_cat.lower() == "general"):
            raw_cat = parts[1]

    cat_key = raw_cat.lower()
    if cat_key in CANONICAL_CATEGORIES:
        category, mapped_type = CANONICAL_CATEGORIES[cat_key]
        if tx_type != "income":
            tx_type = mapped_type
    else:
        category = raw_cat or "General"
        if tx_type not in {"income", "expense", "essential"}:
            tx_type = "essential" if category in {"Utilities & Bills", "Groceries", "Rent"} else "expense"

    try:
        amount = float(item.get("amount") or 0.0)
    except (TypeError, ValueError):
        amount = 0.0

    return {
        "title": raw_title or "Receipt item",
        "category": category,
        "tx_type": tx_type,
        "amount": amount,
    }


def fetch_recent_documents(conn: sqlite3.Connection, user_id: int, limit: int = 5) -> list[dict]:
    rows = conn.execute(
        """
        SELECT doc_id, filename, total_spend, leakage_total, source, created_at
        FROM document_analyses
        WHERE user_id = ?
        ORDER BY doc_id DESC
        LIMIT ?
        """,
        (user_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def _normalize_tx_date(raw_date: str | None) -> str:
    candidate = (raw_date or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate):
        try:
            dt.date.fromisoformat(candidate)
            return f"{candidate} 12:00:00"
        except ValueError:
            pass
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def _build_dashboard_insight(ctx: dict, lang: str) -> str:
    avail = float(ctx.get("available_budget") or 0.0)
    goal = float(ctx.get("savings_goal") or 0.0)
    if avail < 0:
        msg = (
            f"Budget alert: available buffer is ₹{avail:,.0f}, below your ₹{goal:,.0f}/mo savings goal."
        )
    elif avail < goal * 0.25:
        msg = (
            f"Tight buffer: ₹{avail:,.0f} remains this month against a ₹{goal:,.0f}/mo savings goal."
        )
    else:
        msg = (
            f"On track: ₹{avail:,.0f} buffer available this month toward your ₹{goal:,.0f}/mo savings goal."
        )
    return translate_text(msg, lang) if lang != "English" else msg


# --- Routes ---
@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        monthly_income_raw = request.form.get("monthly_income", "").strip()
        savings_goal_raw = request.form.get("monthly_savings_goal", "").strip()
        preferred_language = request.form.get("preferred_language", "English").strip()

        errors = []
        if len(full_name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if not EMAIL_REGEX.match(email):
            errors.append("Please enter a valid email address.")
        if len(password) < 8:
            errors.append("Password must be at least 8 characters long.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if preferred_language not in ALLOWED_LANGUAGES:
            errors.append("Please select a valid preferred language.")

        monthly_income = None
        if monthly_income_raw:
            try:
                monthly_income = float(monthly_income_raw)
                if not math.isfinite(monthly_income) or monthly_income < 0 or monthly_income > 100_000_000:
                    errors.append("Monthly income must be a valid non-negative number.")
            except ValueError:
                errors.append("Monthly income must be a valid number.")

        monthly_savings_goal = 5000.0
        if savings_goal_raw:
            try:
                monthly_savings_goal = float(savings_goal_raw)
                if not math.isfinite(monthly_savings_goal) or monthly_savings_goal < 0 or monthly_savings_goal > 100_000_000:
                    errors.append("Monthly savings goal must be a valid non-negative number.")
            except ValueError:
                errors.append("Monthly savings goal must be a valid number.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("register.html", form_data=request.form)

        password_hash = generate_password_hash(password, method="pbkdf2:sha256")

        try:
            with get_db_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO users
                        (full_name, email, password_hash, monthly_income, monthly_savings_goal, preferred_language)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        full_name,
                        email,
                        password_hash,
                        monthly_income,
                        monthly_savings_goal,
                        preferred_language,
                    ),
                )
                conn.commit()

            flash("Account created successfully! Please log in.", "success")
            return redirect(url_for("login"))

        except sqlite3.IntegrityError:
            flash("An account with this email already exists.", "danger")
            return render_template("register.html", form_data=request.form)
        except sqlite3.Error as err:
            print(f"[Auth DB Error] {type(err).__name__}: {err}")
            flash("A database error occurred. Please try again.", "danger")
            return render_template("register.html", form_data=request.form)

    return render_template("register.html", form_data={})


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        remember_me = request.form.get("remember_me") == "on"

        if not EMAIL_REGEX.match(email) or not password:
            flash("Please enter a valid email and password.", "danger")
            return render_template("login.html", email=email)

        try:
            with get_db_connection() as conn:
                user = conn.execute(
                    """
                    SELECT user_id, full_name, email, password_hash,
                           monthly_income, monthly_savings_goal, preferred_language
                    FROM users
                    WHERE email = ?
                    """,
                    (email,),
                ).fetchone()

            if user and check_password_hash(user["password_hash"], password):
                session.clear()
                session.permanent = remember_me
                session["user_id"] = user["user_id"]
                session["full_name"] = user["full_name"]
                session["email"] = user["email"]
                session["preferred_language"] = user["preferred_language"]
                session["monthly_savings_goal"] = float(
                    user["monthly_savings_goal"] if user["monthly_savings_goal"] is not None else 5000.0
                )

                flash(f"Welcome back, {user['full_name']}!", "success")
                return redirect(url_for("dashboard"))

            flash("Invalid email or password.", "danger")
            return render_template("login.html", email=email)

        except sqlite3.Error as err:
            print(f"[Auth DB Error] {type(err).__name__}: {err}")
            flash("A database error occurred. Please try again.", "danger")
            return render_template("login.html", email=email)

    return render_template("login.html", email="")


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not EMAIL_REGEX.match(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("forgot_password.html")

        try:
            with get_db_connection() as conn:
                user = conn.execute(
                    "SELECT user_id FROM users WHERE email = ?",
                    (email,),
                ).fetchone()

                if user:
                    token = secrets.token_urlsafe(32)
                    expiry = (datetime.utcnow() + timedelta(minutes=30)).isoformat()
                    conn.execute(
                        "UPDATE users SET reset_token = ?, reset_token_expiry = ? WHERE user_id = ?",
                        (token, expiry, user["user_id"]),
                    )
                    conn.commit()

            flash(
                "If an account exists for that email, a password reset link has been sent.",
                "info",
            )
            return redirect(url_for("login"))
        except sqlite3.Error as err:
            print(f"[Auth DB Error] {type(err).__name__}: {err}")
            flash("A database error occurred. Please try again.", "danger")

    return render_template("forgot_password.html")


@app.route("/dashboard")
@login_required
def dashboard():
    with get_db_connection() as conn:
        ctx = compute_financial_context(conn, session["user_id"])
        lang = _current_user_language(conn, session["user_id"])
        session["preferred_language"] = lang
        history = conn.execute(
            """
            SELECT item_name, price, wait_prob, buy_now_prob, avoid_prob, recommendation, reasoning, source, created_at
            FROM purchase_evaluations
            WHERE user_id = ?
            ORDER BY eval_id DESC
            LIMIT 5
            """,
            (session["user_id"],),
        ).fetchall()
        recent_docs = fetch_recent_documents(conn, session["user_id"], limit=5)
        reminder = get_savings_reminder(conn, session["user_id"])
        savings_goals = list_savings_goals(conn, session["user_id"], ctx, reminder=reminder)

        cat_type_rows = conn.execute(
            """
            SELECT category, tx_type, COALESCE(SUM(amount), 0) AS total
            FROM transactions
            WHERE user_id = ?
              AND strftime('%Y-%m', tx_date) = strftime('%Y-%m', 'now')
              AND tx_type IN ('essential', 'expense')
            GROUP BY category, tx_type
            ORDER BY total DESC
            """,
            (session["user_id"],),
        ).fetchall()
        category_type_totals = [
            {
                "category": r["category"],
                "tx_type": r["tx_type"],
                "amount": round(float(r["total"]), 2),
            }
            for r in cat_type_rows
        ]

        latest_rec_row = conn.execute(
            """
            SELECT filename, recurring_json, created_at
            FROM document_analyses
            WHERE user_id = ?
            ORDER BY doc_id DESC
            LIMIT 1
            """,
            (session["user_id"],),
        ).fetchone()
        bill_reminders = []
        if latest_rec_row and latest_rec_row["recurring_json"]:
            try:
                parsed_rec = json.loads(latest_rec_row["recurring_json"])
                if isinstance(parsed_rec, list):
                    bill_reminders = [
                        {
                            "title": str(item.get("title") or "Recurring bill"),
                            "category": str(item.get("category") or "Utilities & Bills"),
                            "amount": round(float(item.get("amount") or 0.0), 2),
                            "source_file": latest_rec_row["filename"],
                        }
                        for item in parsed_rec
                        if isinstance(item, dict) and float(item.get("amount") or 0.0) > 0
                    ]
            except (ValueError, TypeError):
                bill_reminders = []

        doc_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM document_analyses WHERE user_id = ?",
                (session["user_id"],),
            ).fetchone()[0]
        )
        eval_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM purchase_evaluations WHERE user_id = ?",
                (session["user_id"],),
            ).fetchone()[0]
        )
        tx_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM transactions WHERE user_id = ?",
                (session["user_id"],),
            ).fetchone()[0]
        )
        onboarding_row = conn.execute(
            "SELECT onboarding_completed FROM users WHERE user_id = ?",
            (session["user_id"],),
        ).fetchone()
        onboarding_completed = (
            bool(onboarding_row["onboarding_completed"]) if onboarding_row else True
        )
        watchlist_data = list_watchlist_data(conn, session["user_id"])

    dashboard_insight = _build_dashboard_insight(ctx, lang)
    gamification_stats = {
        "doc_count": doc_count,
        "eval_count": eval_count,
        "tx_count": tx_count,
    }

    today = dt.date.today()
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    day_of_month = max(1, today.day)
    actual_spent = round(float(ctx["essential_expenses"]) + float(ctx["discretionary_spent"]), 2)
    cash_balance = round(float(ctx["monthly_income"]) - actual_spent, 2)
    daily_avg_spend = round(actual_spent / day_of_month, 2)
    projected_spend = round(daily_avg_spend * days_in_month, 2)
    projected_balance = round(float(ctx["monthly_income"]) - projected_spend, 2)
    month_forecast = {
        "day_of_month": day_of_month,
        "days_in_month": days_in_month,
        "actual_spent": actual_spent,
        "cash_balance": cash_balance,
        "daily_avg_spend": daily_avg_spend,
        "projected_month_end_spend": projected_spend,
        "projected_month_end_balance": projected_balance,
        "potential_monthly_savings": round(max(0.0, projected_balance), 2),
    }

    return render_template(
        "dashboard.html",
        full_name=session.get("full_name"),
        savings_goal=ctx["savings_goal"],
        language=lang,
        supported_languages=SUPPORTED_LANGUAGE_LABELS,
        dashboard_insight=dashboard_insight,
        ctx=ctx,
        category_type_totals=category_type_totals,
        month_forecast=month_forecast,
        history=[dict(r) for r in history],
        recent_documents=recent_docs,
        savings_reminder=reminder,
        savings_goals=savings_goals,
        goal_categories=GOAL_CATEGORIES,
        bill_reminders=bill_reminders,
        gamification_stats=gamification_stats,
        onboarding_completed=onboarding_completed,
        show_onboarding=not onboarding_completed,
        watchlist_data=watchlist_data,
    )


@app.route("/api/preferences/language", methods=["POST"])
@login_required
def update_language_preference():
    payload = request.get_json(silent=True) or request.form
    lang = str(payload.get("preferred_language") or "English").strip()
    if lang not in ALLOWED_LANGUAGES:
        return jsonify({"error": "Unsupported language selection."}), 400

    with get_db_connection() as conn:
        conn.execute(
            "UPDATE users SET preferred_language = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
            (lang, session["user_id"]),
        )
        conn.commit()
        ctx = compute_financial_context(conn, session["user_id"])

    session["preferred_language"] = lang
    return jsonify(
        {
            "preferred_language": lang,
            "dashboard_insight": _build_dashboard_insight(ctx, lang),
            "context": ctx,
        }
    )


@app.route("/transactions/quick-add", methods=["POST"])
@login_required
def quick_add_transaction():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "General").strip()
    tx_type = request.form.get("tx_type", "expense").strip()
    amount_raw = request.form.get("amount", "").strip()

    if tx_type not in {"income", "expense", "essential"}:
        flash("Invalid transaction type.", "danger")
        return redirect(url_for("dashboard"))

    try:
        amount = float(amount_raw)
        if not title or not math.isfinite(amount) or amount <= 0 or amount > 100_000_000:
            raise ValueError()
    except ValueError:
        flash("Enter a valid description and positive amount.", "danger")
        return redirect(url_for("dashboard"))

    norm = normalize_parsed_item(
        {"title": title, "category": category or title, "tx_type": tx_type, "amount": amount}
    )

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO transactions (user_id, title, category, tx_type, amount)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session["user_id"], norm["title"], norm["category"], norm["tx_type"], norm["amount"]),
        )
        conn.commit()

    flash("Financial entry saved.", "success")
    return redirect(url_for("dashboard"))


@app.route("/api/voice-expense/parse", methods=["POST"])
@login_required
def voice_expense_parse():
    audio_file = request.files.get("audio")
    if not audio_file or not audio_file.filename:
        return jsonify({"error": "Please record or upload an audio clip."}), 400

    ext = os.path.splitext(audio_file.filename.lower())[1]
    if ext and ext not in ALLOWED_AUDIO_EXTS:
        return jsonify({"error": f"Unsupported audio format ({ext})."}), 400

    raw_bytes = audio_file.read()
    if not raw_bytes:
        return jsonify({"error": "Recorded audio is empty. Please try speaking again."}), 400
    if len(raw_bytes) > 10 * 1024 * 1024:
        return jsonify({"error": "Audio file exceeds 10 MB limit."}), 400

    lang = (request.form.get("language_code") or "auto").strip()
    stt = transcribe_voice_audio(raw_bytes, audio_file.filename, audio_file.mimetype or "", lang)
    if not stt.get("ok"):
        return jsonify({"error": stt.get("error", "Transcription failed.")}), 422

    draft = parse_expense_from_transcript(stt["transcript"], stt.get("language_code"))
    return jsonify({"transcription": stt, "draft": draft})


@app.route("/api/voice-expense/confirm", methods=["POST"])
@login_required
def voice_expense_confirm():
    payload = request.get_json(silent=True) or {}
    raw_title = str(payload.get("description") or payload.get("title") or "").strip()
    raw_category = str(payload.get("category") or "General").strip()
    raw_type = str(payload.get("tx_type") or "expense").strip().lower()
    raw_date = str(payload.get("date") or "").strip()

    try:
        amount = float(payload.get("amount"))
    except (TypeError, ValueError):
        return jsonify({"error": "A valid positive amount is required before saving."}), 400

    if not raw_title or not math.isfinite(amount) or amount <= 0 or amount > 100_000_000:
        return jsonify({"error": "Description and a positive amount are required."}), 400

    if raw_type not in {"expense", "essential", "income"}:
        raw_type = "expense"

    norm = normalize_parsed_item(
        {
            "title": raw_title,
            "category": raw_category or "General",
            "tx_type": raw_type,
            "amount": amount,
        }
    )
    tx_date = _normalize_tx_date(raw_date)

    with get_db_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO transactions (user_id, title, category, tx_type, amount, tx_date)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                session["user_id"],
                norm["title"],
                norm["category"],
                norm["tx_type"],
                norm["amount"],
                tx_date,
            ),
        )
        conn.commit()
        ctx = compute_financial_context(conn, session["user_id"])

    return jsonify(
        {
            "saved": True,
            "tx_id": cur.lastrowid,
            "transaction": {
                "title": norm["title"],
                "category": norm["category"],
                "tx_type": norm["tx_type"],
                "amount": norm["amount"],
                "tx_date": tx_date,
            },
            "context": ctx,
        }
    )


@app.route("/api/before-you-buy", methods=["POST"])
@login_required
def before_you_buy():
    payload = request.get_json(silent=True) or request.form
    item_name = str(payload.get("item_name", "")).strip()
    price_raw = payload.get("price", "")

    try:
        price = float(price_raw)
        if not item_name or not math.isfinite(price) or price <= 0 or price > 100_000_000:
            return jsonify({"error": "Please enter a valid item name and price."}), 400
    except (TypeError, ValueError):
        return jsonify({"error": "Price must be a valid number."}), 400

    with get_db_connection() as conn:
        ctx = compute_financial_context(conn, session["user_id"])
        lang = _current_user_language(conn, session["user_id"])

        watchlist_item = None
        wl_id_raw = payload.get("watchlist_item_id")
        if wl_id_raw not in (None, ""):
            try:
                watchlist_item = get_watchlist_item(conn, session["user_id"], int(wl_id_raw))
            except (TypeError, ValueError):
                watchlist_item = None
        if watchlist_item is None:
            wl_all = list_watchlist_data(conn, session["user_id"])["items"]
            item_lower = item_name.lower()
            for cand in wl_all:
                if cand["product_name"].strip().lower() == item_lower:
                    watchlist_item = cand
                    break

        active_goals = list_savings_goals(conn, session["user_id"], ctx)
        goals_summary = {
            "active_count": len(active_goals),
            "total_remaining": round(
                sum(
                    max(
                        0.0,
                        float(
                            (g.get("metrics") or {}).get("remaining_amount")
                            or (float(g.get("target_amount") or 0.0) - float(g.get("saved_amount") or 0.0))
                        ),
                    )
                    for g in active_goals
                ),
                2,
            ),
        }

        result = evaluate_purchase_with_prism(
            item_name,
            price,
            ctx,
            watchlist_item=watchlist_item,
            goals_summary=goals_summary,
        )

        probs = result["probabilities"]
        conn.execute(
            """
            INSERT INTO purchase_evaluations
                (user_id, item_name, price, wait_prob, buy_now_prob, avoid_prob, recommendation, reasoning, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session["user_id"],
                item_name,
                price,
                probs["wait"],
                probs["buy_now"],
                probs["avoid"],
                result["recommendation"],
                result["reasoning"],
                result["source"],
            ),
        )
        conn.commit()

        history = conn.execute(
            """
            SELECT item_name, price, wait_prob, buy_now_prob, avoid_prob, recommendation, reasoning, source, created_at
            FROM purchase_evaluations
            WHERE user_id = ?
            ORDER BY eval_id DESC
            LIMIT 5
            """,
            (session["user_id"],),
        ).fetchall()

    translated_result = dict(result)
    if lang != "English":
        translated_result = translate_fields(translated_result, ["reasoning"], lang)
        translated_result["recommendation_label"] = translate_text(
            str(result.get("recommendation") or ""), lang
        )

    return jsonify(
        {
            "item_name": item_name,
            "price": price,
            "language": lang,
            "context": ctx,
            "evaluation": translated_result,
            "history": [dict(r) for r in history],
        }
    )


@app.route("/api/documents/analyze", methods=["POST"])
@login_required
def analyze_document_route():
    file = request.files.get("document")
    import_to_tx = request.form.get("import_transactions", "true").lower() == "true"

    if not file or not file.filename:
        return jsonify({"error": "Please select a receipt, bill, CSV, or TXT file."}), 400

    if not allowed_document(file.filename):
        return jsonify({"error": "Unsupported file type. Use PNG, JPG, WEBP, PDF, CSV, or TXT."}), 400

    raw_bytes = file.read()
    if not raw_bytes:
        return jsonify({"error": "Uploaded file is empty."}), 400

    report = analyze_document(file.filename, file.mimetype or "", raw_bytes)

    with get_db_connection() as conn:
        ctx_before = compute_financial_context(conn, session["user_id"])
        lang = _current_user_language(conn, session["user_id"])

        imported_count = 0
        updated_count = 0
        skipped_duplicates = 0
        recomputed_leakage = 0.0

        for raw_item in report.get("items", []):
            item = normalize_parsed_item(raw_item)
            amount = item["amount"]
            if amount <= 0:
                continue

            title = item["title"]
            category = item["category"]
            tx_type = item["tx_type"]

            if tx_type == "expense" and category.lower() in DISCRETIONARY_CATEGORIES:
                recomputed_leakage += amount

            if not import_to_tx:
                continue

            exact_dup = conn.execute(
                """
                SELECT tx_id FROM transactions
                WHERE user_id = ?
                  AND LOWER(title) = LOWER(?)
                  AND tx_type = ?
                  AND ABS(amount - ?) < 0.01
                  AND DATE(tx_date) = DATE('now')
                LIMIT 1
                """,
                (session["user_id"], title, tx_type, amount),
            ).fetchone()

            if exact_dup:
                skipped_duplicates += 1
                continue

            conn.execute(
                """
                INSERT INTO transactions (user_id, title, category, tx_type, amount)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session["user_id"], title, category, tx_type, amount),
            )
            imported_count += 1

        effective_leakage = (
            float(report.get("leakage_total") or 0.0)
            if float(report.get("leakage_total") or 0.0) > 0
            else round(recomputed_leakage, 2)
        )

        dup_scan = conn.execute(
            """
            SELECT doc_id FROM document_analyses
            WHERE user_id = ?
              AND LOWER(filename) = LOWER(?)
              AND ABS(total_spend - ?) < 0.01
              AND source = ?
              AND DATE(created_at) = DATE('now')
            LIMIT 1
            """,
            (session["user_id"], report["filename"], report["total_spend"], report["source"]),
        ).fetchone()
        duplicate_scan = dup_scan is not None

        if not duplicate_scan:
            conn.execute(
                """
                INSERT INTO document_analyses
                    (user_id, filename, total_spend, leakage_total, category_json, recurring_json, highlights_json, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session["user_id"],
                    report["filename"],
                    report["total_spend"],
                    effective_leakage,
                    json.dumps(report["category_breakdown"]),
                    json.dumps(report["recurring_items"]),
                    json.dumps(report["highlights"]),
                    report["source"],
                ),
            )

        conn.commit()
        ctx_after = compute_financial_context(conn, session["user_id"])
        recent_docs = fetch_recent_documents(conn, session["user_id"], limit=5)

    buffer_delta = round(ctx_after["available_budget"] - ctx_before["available_budget"], 2)

    translated_report = dict(report)
    if lang != "English":
        highlights = report.get("highlights") or []
        translated_report["highlights"] = [translate_text(h, lang) for h in highlights]

    return jsonify(
        {
            "report": translated_report,
            "language": lang,
            "context": ctx_after,
            "imported_count": imported_count,
            "updated_count": updated_count,
            "skipped_duplicates": skipped_duplicates,
            "duplicate_scan": duplicate_scan,
            "recomputed_leakage": round(recomputed_leakage, 2),
            "buffer_delta": buffer_delta,
            "recent_documents": recent_docs,
        }
    )


@app.route("/api/documents/clear-history", methods=["POST"])
@login_required
def clear_document_history():
    user_id = session["user_id"]
    with get_db_connection() as conn:
        cur = conn.execute(
            "DELETE FROM document_analyses WHERE user_id = ?",
            (user_id,),
        )
        conn.commit()
        ctx = compute_financial_context(conn, user_id)

    return jsonify(
        {
            "deleted_count": cur.rowcount,
            "recent_documents": [],
            "context": ctx,
        }
    )


@app.route("/api/savings-coach", methods=["POST"])
@login_required
def savings_coach_route():
    with get_db_connection() as conn:
        ctx = compute_financial_context(conn, session["user_id"])
        lang = _current_user_language(conn, session["user_id"])
        watchlist_items = list_watchlist_data(conn, session["user_id"])["items"]

    coaching = generate_savings_coaching(ctx, watchlist_items=watchlist_items)

    if lang != "English":
        coaching = translate_fields(coaching, ["message", "recurring_overlap_note"], lang)
        coaching["recommendations"] = [
            {
                **translate_fields(rec, ["title", "action", "reason"], lang),
                "category_label": translate_text(str(rec.get("category") or ""), lang),
            }
            for rec in (coaching.get("recommendations") or [])
        ]
        coaching["watchlist_insights"] = [
            translate_fields(ins, ["message"], lang)
            for ins in (coaching.get("watchlist_insights") or [])
        ]

    return jsonify(
        {
            "language": lang,
            "context": ctx,
            "coaching": coaching,
        }
    )


@app.route("/api/savings-reminder", methods=["GET"])
@login_required
def get_savings_reminder_route():
    client_date = request.args.get("client_date")
    with get_db_connection() as conn:
        reminder = get_savings_reminder(conn, session["user_id"], client_date=client_date)
    return jsonify({"reminder": reminder})


@app.route("/api/savings-reminder", methods=["POST"])
@login_required
def save_savings_reminder_route():
    payload = request.get_json(silent=True) or request.form
    is_enabled = payload.get("is_enabled")
    if isinstance(is_enabled, str):
        is_enabled = is_enabled.strip().lower() in {"1", "true", "yes", "on"}

    try:
        with get_db_connection() as conn:
            reminder = save_savings_reminder(
                conn,
                session["user_id"],
                reminder_time=payload.get("reminder_time", ""),
                start_amount=payload.get("start_amount"),
                daily_increment=payload.get("daily_increment"),
                is_enabled=is_enabled,
                client_date=payload.get("client_date"),
                client_time=payload.get("client_time"),
            )
        return jsonify({"reminder": reminder})
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/savings-reminder/toggle", methods=["POST"])
@login_required
def toggle_savings_reminder_route():
    payload = request.get_json(silent=True) or {}
    raw_enabled = payload.get("is_enabled")
    if isinstance(raw_enabled, str):
        is_enabled = raw_enabled.strip().lower() in {"1", "true", "yes", "on"}
    else:
        is_enabled = bool(raw_enabled)

    with get_db_connection() as conn:
        reminder = set_savings_reminder_enabled(
            conn,
            session["user_id"],
            is_enabled=is_enabled,
            client_date=payload.get("client_date"),
        )
    return jsonify({"reminder": reminder})


@app.route("/api/savings-reminder/trigger", methods=["POST"])
@login_required
def trigger_savings_reminder_route():
    payload = request.get_json(silent=True) or {}
    with get_db_connection() as conn:
        reminder = mark_savings_reminder_triggered(
            conn,
            session["user_id"],
            client_date=payload.get("client_date"),
        )
    return jsonify({"reminder": reminder})


@app.route("/api/savings-reminder/link-goal", methods=["POST"])
@login_required
def link_savings_reminder_goal_route():
    user_id = session["user_id"]
    payload = request.get_json(silent=True) or {}
    raw_goal_id = payload.get("goal_id")
    client_date = payload.get("client_date")

    goal_id = None
    if raw_goal_id not in (None, "", "none", "null"):
        try:
            goal_id = int(raw_goal_id)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid goal ID."}), 400

    with get_db_connection() as conn:
        if goal_id is not None:
            init_savings_goals_table(conn)
            exists = conn.execute(
                "SELECT goal_id FROM savings_goals WHERE goal_id = ? AND user_id = ?",
                (goal_id, user_id),
            ).fetchone()
            if not exists:
                return jsonify({"error": "Selected savings goal was not found."}), 404

        reminder = set_savings_reminder_linked_goal(
            conn, user_id, goal_id=goal_id, client_date=client_date
        )
        ctx = compute_financial_context(conn, user_id)
        goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)

    return jsonify({"reminder": reminder, "goals": goals})


@app.route("/api/savings-reminder/mark-saved", methods=["POST"])
@login_required
def mark_savings_reminder_saved_route():
    user_id = session["user_id"]
    payload = request.get_json(silent=True) or {}
    client_date = payload.get("client_date")
    with get_db_connection() as conn:
        before = get_savings_reminder(conn, user_id, client_date=client_date)
        reminder = mark_savings_reminder_saved_today(
            conn,
            user_id,
            client_date=client_date,
        )
        goal_sync = {"credited": False, "credited_amount": 0.0, "reason": "no_linked_goal"}
        linked_id = reminder.get("linked_goal_id")
        if linked_id:
            if before.get("already_saved_today"):
                goal_sync = {
                    "credited": False,
                    "credited_amount": 0.0,
                    "goal_id": linked_id,
                    "reason": "already_saved_today",
                }
            else:
                goal_sync = apply_challenge_credit_to_goal(
                    conn,
                    user_id,
                    int(linked_id),
                    reminder["today_date"],
                    float(before["suggested_amount"]),
                )
        ctx = compute_financial_context(conn, user_id)
        goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
    return jsonify({"reminder": reminder, "goal_sync": goal_sync, "goals": goals})


@app.route("/api/savings-reminder/reset", methods=["POST"])
@login_required
def reset_savings_reminder_route():
    payload = request.get_json(silent=True) or {}
    with get_db_connection() as conn:
        reminder = reset_savings_reminder(
            conn,
            session["user_id"],
            client_date=payload.get("client_date"),
        )
    return jsonify({"reminder": reminder})


@app.route("/api/buying-season-advisor", methods=["POST"])
@login_required
def buying_season_advisor_route():
    payload = request.get_json(silent=True) or request.form
    product_name = str(payload.get("product_name") or payload.get("product") or "").strip()
    current_price_raw = payload.get("current_price")

    current_price = None
    if current_price_raw is not None and str(current_price_raw).strip() != "":
        try:
            current_price = float(str(current_price_raw).replace(",", "").strip())
            if not math.isfinite(current_price) or current_price <= 0 or current_price > 100_000_000:
                return jsonify({"error": "Observed price must be greater than ₹0."}), 400
        except (TypeError, ValueError):
            return jsonify({"error": "Observed price must be a valid number."}), 400

    try:
        advice = advise_buying_season(product_name, current_price=current_price)
    except ValueError as err:
        return jsonify({"error": str(err)}), 400

    with get_db_connection() as conn:
        lang = _current_user_language(conn, session["user_id"])

    if lang != "English":
        advice = translate_fields(
            advice,
            [
                "category",
                "recommended_season",
                "demand_summary",
                "why_wait",
                "target_price_advice",
                "disclaimer",
            ],
            lang,
        )
        advice["timing_signal_label"] = translate_text(
            str(advice.get("timing_signal") or ""), lang
        )
        advice["buying_tips"] = [
            translate_text(tip, lang) for tip in (advice.get("buying_tips") or [])
        ]

    return jsonify({"language": lang, "advice": advice})


@app.route("/api/trip-finder/search", methods=["POST"])
@login_required
def trip_finder_search_route():
    payload = request.get_json(silent=True) or request.form
    try:
        budget = float(str(payload.get("budget") or "").replace(",", "").strip())
        if not math.isfinite(budget) or budget <= 0 or budget > 100_000_000:
            return jsonify({"error": "Please enter a valid travel budget in INR."}), 400
    except (TypeError, ValueError):
        return jsonify({"error": "Please enter a valid travel budget in INR."}), 400

    raw_travellers = payload.get("travellers")
    try:
        travellers = int(raw_travellers) if raw_travellers not in (None, "") else 1
    except (TypeError, ValueError):
        return jsonify({"error": "Number of travellers must be a whole number."}), 400

    raw_days = payload.get("duration_days")
    try:
        duration_days = int(raw_days) if raw_days not in (None, "") else 5
    except (TypeError, ValueError):
        return jsonify({"error": "Trip duration must be a whole number of days."}), 400

    departure_city = str(payload.get("departure_city") or "").strip()
    preferences = str(payload.get("preferences") or "").strip()
    travel_month = str(payload.get("travel_month") or "").strip()

    try:
        plan = find_trips_with_sarvam(
            budget=budget,
            departure_city=departure_city,
            preferences=preferences,
            travellers=travellers,
            duration_days=duration_days,
            travel_month=travel_month,
        )
        return jsonify({"plan": plan})
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/trip-finder/listen", methods=["POST"])
@login_required
def trip_finder_listen_route():
    payload = request.get_json(silent=True) or {}
    language = str(payload.get("language") or "English").strip()
    if language not in {"English", "Tamil", "Hindi"}:
        return jsonify({"error": "Choose English, Tamil, or Hindi for voice output."}), 400

    query = payload.get("query") if isinstance(payload.get("query"), dict) else None
    destination = payload.get("destination")
    destinations = payload.get("destinations")

    text = ""
    scope = "custom"
    if isinstance(destination, dict):
        text = build_destination_speech_text(destination, query=query, include_note=True)
        scope = "destination"
    elif isinstance(destinations, list) and destinations:
        text = build_all_destinations_speech_text(destinations[:4], query=query)
        scope = "all"
    else:
        text = str(payload.get("text") or "").strip()

    if not text:
        return jsonify({"error": "No destination recommendation details available to read aloud."}), 400

    result = synthesize_trip_voice(text, language_label=language)
    if not result.get("ok"):
        return jsonify({"error": result.get("error", "Voice synthesis failed.")}), 502
    result["scope"] = scope
    return jsonify(result)


@app.route("/api/savings-goals", methods=["GET"])
@login_required
def list_savings_goals_route():
    user_id = session["user_id"]
    with get_db_connection() as conn:
        ctx = compute_financial_context(conn, user_id)
        reminder = get_savings_reminder(conn, user_id)
        goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
        unallocated = get_unallocated_challenge_funds(conn, user_id, reminder)
    return jsonify({
        "goals": goals,
        "context": ctx,
        "reminder": reminder,
        "unallocated_challenge_funds": unallocated,
    })


@app.route("/api/savings-goals", methods=["POST"])
@login_required
def create_savings_goal_route():
    user_id = session["user_id"]
    payload = request.get_json(silent=True) or request.form
    try:
        with get_db_connection() as conn:
            ctx = compute_financial_context(conn, user_id)
            reminder = get_savings_reminder(conn, user_id)
            goal = create_savings_goal(conn, user_id, payload, ctx, reminder=reminder)
            goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
        return jsonify({"goal": goal, "goals": goals, "context": ctx}), 201
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/savings-goals/<int:goal_id>", methods=["PUT"])
@login_required
def update_savings_goal_route(goal_id: int):
    user_id = session["user_id"]
    payload = request.get_json(silent=True) or request.form
    try:
        with get_db_connection() as conn:
            ctx = compute_financial_context(conn, user_id)
            reminder = get_savings_reminder(conn, user_id)
            goal = update_savings_goal(conn, user_id, goal_id, payload, ctx, reminder=reminder)
            if goal is None:
                return jsonify({"error": "Savings goal not found."}), 404
            goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
        return jsonify({"goal": goal, "goals": goals, "context": ctx})
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/savings-goals/<int:goal_id>/contribute", methods=["POST"])
@login_required
def contribute_savings_goal_route(goal_id: int):
    user_id = session["user_id"]
    payload = request.get_json(silent=True) or request.form
    try:
        with get_db_connection() as conn:
            ctx = compute_financial_context(conn, user_id)
            reminder = get_savings_reminder(conn, user_id)
            goal = contribute_to_savings_goal(
                conn, user_id, goal_id, payload.get("amount"), ctx, reminder=reminder
            )
            if goal is None:
                return jsonify({"error": "Savings goal not found."}), 404
            goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
        return jsonify({"goal": goal, "goals": goals, "context": ctx})
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/savings-goals/<int:goal_id>/allocate-challenge", methods=["POST"])
@login_required
def allocate_challenge_to_goal_route(goal_id: int):
    user_id = session["user_id"]
    payload = request.get_json(silent=True) or {}
    try:
        with get_db_connection() as conn:
            reminder = get_savings_reminder(conn, user_id, client_date=payload.get("client_date"))
            alloc = allocate_unallocated_challenge_funds(
                conn, user_id, goal_id, reminder, amount_raw=payload.get("amount")
            )
            if alloc.get("reason") == "goal_not_found":
                return jsonify({"error": "Savings goal not found."}), 404
            ctx = compute_financial_context(conn, user_id)
            goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
        return jsonify({
            "allocation": alloc,
            "goals": goals,
            "reminder": reminder,
            "context": ctx,
        })
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/savings-goals/<int:goal_id>/evaluate", methods=["POST"])
@login_required
def reevaluate_savings_goal_route(goal_id: int):
    user_id = session["user_id"]
    with get_db_connection() as conn:
        ctx = compute_financial_context(conn, user_id)
        reminder = get_savings_reminder(conn, user_id)
        goal = reevaluate_savings_goal(conn, user_id, goal_id, ctx, reminder=reminder)
        if goal is None:
            return jsonify({"error": "Savings goal not found."}), 404
        goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
    return jsonify({"goal": goal, "goals": goals, "context": ctx})


@app.route("/api/savings-goals/<int:goal_id>", methods=["DELETE"])
@login_required
def delete_savings_goal_route(goal_id: int):
    user_id = session["user_id"]
    with get_db_connection() as conn:
        deleted = delete_savings_goal(conn, user_id, goal_id)
        if not deleted:
            return jsonify({"error": "Savings goal not found."}), 404
        ctx = compute_financial_context(conn, user_id)
        reminder = get_savings_reminder(conn, user_id)
        goals = list_savings_goals(conn, user_id, ctx, reminder=reminder)
    return jsonify({"deleted": True, "goals": goals, "reminder": reminder, "context": ctx})


@app.route("/api/goals/set", methods=["POST"])
@login_required
def set_monthly_savings_goal_route():
    payload = request.get_json(silent=True) or {}
    try:
        goal_amount = float(str(payload.get("monthly_savings_goal") or "").replace(",", "").strip())
    except (TypeError, ValueError):
        return jsonify({"error": "Please enter a valid savings goal amount."}), 400

    if not math.isfinite(goal_amount) or goal_amount <= 0 or goal_amount > 50_000_000:
        return jsonify({"error": "Monthly savings goal must be greater than ₹0."}), 400

    goal_amount = round(goal_amount, 2)
    goal_label = str(payload.get("goal_label") or "").strip()[:100]

    with get_db_connection() as conn:
        conn.execute(
            "UPDATE users SET monthly_savings_goal = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
            (goal_amount, session["user_id"]),
        )
        conn.commit()
        ctx = compute_financial_context(conn, session["user_id"])
        lang = _current_user_language(conn, session["user_id"])

    session["monthly_savings_goal"] = goal_amount
    return jsonify(
        {
            "saved": True,
            "monthly_savings_goal": goal_amount,
            "goal_label": goal_label,
            "dashboard_insight": _build_dashboard_insight(ctx, lang),
            "context": ctx,
        }
    )


@app.route("/api/watchlist", methods=["GET"])
@login_required
def watchlist_list_route():
    with get_db_connection() as conn:
        data = list_watchlist_data(conn, session["user_id"])
    return jsonify(data)


@app.route("/api/watchlist", methods=["POST"])
@login_required
def watchlist_add_route():
    payload = request.get_json(silent=True) or request.form
    try:
        with get_db_connection() as conn:
            created = add_watchlist_item(conn, session["user_id"], payload)
            data = list_watchlist_data(conn, session["user_id"])
        return jsonify({**created, **data}), 201
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/watchlist/<int:item_id>", methods=["PUT"])
@login_required
def watchlist_update_route(item_id: int):
    payload = request.get_json(silent=True) or {}
    try:
        with get_db_connection() as conn:
            updated = update_watchlist_item(conn, session["user_id"], item_id, payload)
            if not updated:
                return jsonify({"error": "Watchlist product not found."}), 404
            data = list_watchlist_data(conn, session["user_id"])
        return jsonify({**updated, **data})
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/watchlist/<int:item_id>/price", methods=["POST"])
@login_required
def watchlist_price_update_route(item_id: int):
    payload = request.get_json(silent=True) or request.form
    try:
        with get_db_connection() as conn:
            updated = record_price_update(
                conn,
                session["user_id"],
                item_id,
                payload.get("price"),
                source="manual",
                note=str(payload.get("note") or ""),
            )
            if not updated:
                return jsonify({"error": "Watchlist product not found."}), 404
            data = list_watchlist_data(conn, session["user_id"])
        return jsonify({**updated, **data})
    except ValueError as err:
        return jsonify({"error": str(err)}), 400


@app.route("/api/watchlist/<int:item_id>/check", methods=["POST"])
@login_required
def watchlist_check_provider_route(item_id: int):
    with get_db_connection() as conn:
        item = get_watchlist_item(conn, session["user_id"], item_id)
        if not item:
            return jsonify({"error": "Watchlist product not found."}), 404

        provider_result = fetch_price_from_provider(item)
        if not provider_result.get("updated"):
            data = list_watchlist_data(conn, session["user_id"])
            return jsonify({"checked": False, "provider_result": provider_result, **data})

        updated = record_price_update(
            conn,
            session["user_id"],
            item_id,
            provider_result["price"],
            source="provider_api",
            note=f"Checked via {provider_result.get('provider') or 'price API'}",
            image_url=provider_result.get("image_url"),
        )
        data = list_watchlist_data(conn, session["user_id"])
    return jsonify({"checked": True, "provider_result": provider_result, **updated, **data})


@app.route("/api/watchlist/<int:item_id>/history", methods=["GET"])
@login_required
def watchlist_history_route(item_id: int):
    with get_db_connection() as conn:
        hist = get_item_history(conn, session["user_id"], item_id)
        if not hist:
            return jsonify({"error": "Watchlist product not found."}), 404
    return jsonify(hist)


@app.route("/api/watchlist/<int:item_id>", methods=["DELETE"])
@login_required
def watchlist_delete_route(item_id: int):
    with get_db_connection() as conn:
        deleted = delete_watchlist_item(conn, session["user_id"], item_id)
        if not deleted:
            return jsonify({"error": "Watchlist product not found."}), 404
        data = list_watchlist_data(conn, session["user_id"])
    return jsonify({"deleted": True, **data})


@app.route("/api/watchlist/notifications", methods=["GET"])
@login_required
def watchlist_notifications_route():
    with get_db_connection() as conn:
        data = list_watchlist_data(conn, session["user_id"])
    return jsonify(
        {
            "notifications": data["notifications"],
            "unread_count": data["summary"]["unread_notifications"],
        }
    )


@app.route("/api/watchlist/notifications/read", methods=["POST"])
@login_required
def watchlist_notifications_read_route():
    payload = request.get_json(silent=True) or {}
    notif_id = payload.get("notif_id")
    try:
        parsed_id = int(notif_id) if notif_id not in (None, "") else None
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid notification ID."}), 400
    with get_db_connection() as conn:
        marked = mark_notifications_read(conn, session["user_id"], notif_id=parsed_id)
        data = list_watchlist_data(conn, session["user_id"])
    return jsonify({"marked_count": marked, **data})


@app.route("/api/onboarding/complete", methods=["POST"])
@login_required
def complete_onboarding():
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE users
            SET onboarding_completed = 1,
                onboarding_completed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = ?
            """,
            (session["user_id"],),
        )
        conn.commit()
    return jsonify({"onboarding_completed": True})


@app.route("/api/onboarding/restart", methods=["POST"])
@login_required
def restart_onboarding():
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE users
            SET onboarding_completed = 0,
                onboarding_completed_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = ?
            """,
            (session["user_id"],),
        )
        conn.commit()
    return jsonify({"onboarding_completed": False})


@app.route("/health")
def health_check():
    try:
        with get_db_connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return jsonify({"status": "ok"}), 200
    except sqlite3.Error:
        return jsonify({"status": "error"}), 503


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


if __name__ == "__main__":
    init_db()
    debug_enabled = os.getenv("FLASK_DEBUG", "0").strip().lower() in {"1", "true", "yes"}
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=debug_enabled)