import datetime as dt
import math
import re
import sqlite3

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DEFAULT_REMINDER_TIME = "20:00"
DEFAULT_START_AMOUNT = 50.0
DEFAULT_DAILY_INCREMENT = 50.0


def init_savings_reminder_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS savings_reminders (
            reminder_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            reminder_time TEXT NOT NULL DEFAULT '20:00',
            start_amount REAL NOT NULL DEFAULT 50.0,
            daily_increment REAL NOT NULL DEFAULT 50.0,
            start_date TEXT NOT NULL,
            is_enabled INTEGER NOT NULL DEFAULT 1,
            last_triggered_date TEXT DEFAULT NULL,
            last_saved_date TEXT DEFAULT NULL,
            total_saved REAL NOT NULL DEFAULT 0.0,
            linked_goal_id INTEGER DEFAULT NULL,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(savings_reminders)").fetchall()}
    if "linked_goal_id" not in cols:
        conn.execute("ALTER TABLE savings_reminders ADD COLUMN linked_goal_id INTEGER DEFAULT NULL")


def parse_local_date(raw_date: str | None) -> dt.date:
    candidate = (raw_date or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate):
        try:
            return dt.date.fromisoformat(candidate)
        except ValueError:
            pass
    return dt.date.today()


def validate_reminder_time(raw_time: str | None) -> str:
    candidate = (raw_time or "").strip()
    if not TIME_RE.match(candidate):
        raise ValueError("Reminder time must be in 24-hour HH:MM format (00:00 to 23:59).")
    return candidate


def validate_amount(raw_value, field_name: str, allow_zero: bool = False) -> float:
    try:
        val = float(raw_value)
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} must be a valid number.")
    if not math.isfinite(val):
        raise ValueError(f"{field_name} must be a finite number.")
    if allow_zero:
        if val < 0:
            raise ValueError(f"{field_name} cannot be negative.")
    else:
        if val <= 0:
            raise ValueError(f"{field_name} must be greater than ₹0.")
    if val > 1_000_000:
        raise ValueError(f"{field_name} is too large.")
    return round(val, 2)


def _format_reminder_state(row: sqlite3.Row, today: dt.date) -> dict:
    start_date = parse_local_date(row["start_date"])
    days_elapsed = max(0, (today - start_date).days)
    day_number = days_elapsed + 1
    start_amount = round(float(row["start_amount"]), 2)
    daily_increment = round(float(row["daily_increment"]), 2)
    suggested_amount = round(start_amount + days_elapsed * daily_increment, 2)
    next_amount = round(suggested_amount + daily_increment, 2)
    today_iso = today.isoformat()
    last_triggered = row["last_triggered_date"]
    last_saved = row["last_saved_date"]

    return {
        "reminder_time": row["reminder_time"],
        "start_amount": start_amount,
        "daily_increment": daily_increment,
        "start_date": start_date.isoformat(),
        "is_enabled": bool(row["is_enabled"]),
        "day_number": day_number,
        "suggested_amount": suggested_amount,
        "next_amount": next_amount,
        "last_triggered_date": last_triggered,
        "already_triggered_today": last_triggered == today_iso,
        "last_saved_date": last_saved,
        "already_saved_today": last_saved == today_iso,
        "total_saved": round(float(row["total_saved"] or 0.0), 2),
        "linked_goal_id": row["linked_goal_id"] if "linked_goal_id" in row.keys() else None,
        "today_date": today_iso,
    }


def _ensure_row(conn: sqlite3.Connection, user_id: int, today: dt.date) -> sqlite3.Row:
    init_savings_reminder_table(conn)
    row = conn.execute(
        "SELECT * FROM savings_reminders WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO savings_reminders
                (user_id, reminder_time, start_amount, daily_increment, start_date, is_enabled, total_saved)
            VALUES (?, ?, ?, ?, ?, 1, 0.0)
            """,
            (
                user_id,
                DEFAULT_REMINDER_TIME,
                DEFAULT_START_AMOUNT,
                DEFAULT_DAILY_INCREMENT,
                today.isoformat(),
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM savings_reminders WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return row


def get_savings_reminder(
    conn: sqlite3.Connection,
    user_id: int,
    client_date: str | None = None,
) -> dict:
    today = parse_local_date(client_date)
    row = _ensure_row(conn, user_id, today)
    return _format_reminder_state(row, today)


def save_savings_reminder(
    conn: sqlite3.Connection,
    user_id: int,
    reminder_time: str,
    start_amount,
    daily_increment,
    is_enabled: bool | None = None,
    client_date: str | None = None,
    client_time: str | None = None,
) -> dict:
    today = parse_local_date(client_date)
    clean_time = validate_reminder_time(reminder_time)
    clean_start = validate_amount(start_amount, "Starting amount", allow_zero=False)
    clean_increment = validate_amount(daily_increment, "Daily increment", allow_zero=True)

    row = _ensure_row(conn, user_id, today)
    enabled_val = int(bool(is_enabled)) if is_enabled is not None else int(row["is_enabled"])
    last_triggered = row["last_triggered_date"]

    # If the user reschedules to a later time today after an earlier alarm, allow it to ring again today.
    if (
        clean_time != row["reminder_time"]
        and last_triggered == today.isoformat()
        and client_time
        and TIME_RE.match(client_time.strip())
        and clean_time > client_time.strip()
    ):
        last_triggered = None

    conn.execute(
        """
        UPDATE savings_reminders
        SET reminder_time = ?,
            start_amount = ?,
            daily_increment = ?,
            is_enabled = ?,
            last_triggered_date = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ?
        """,
        (clean_time, clean_start, clean_increment, enabled_val, last_triggered, user_id),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM savings_reminders WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return _format_reminder_state(updated, today)


def set_savings_reminder_enabled(
    conn: sqlite3.Connection,
    user_id: int,
    is_enabled: bool,
    client_date: str | None = None,
) -> dict:
    today = parse_local_date(client_date)
    _ensure_row(conn, user_id, today)
    conn.execute(
        """
        UPDATE savings_reminders
        SET is_enabled = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ?
        """,
        (int(bool(is_enabled)), user_id),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM savings_reminders WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return _format_reminder_state(updated, today)


def mark_savings_reminder_triggered(
    conn: sqlite3.Connection,
    user_id: int,
    client_date: str | None = None,
) -> dict:
    today = parse_local_date(client_date)
    _ensure_row(conn, user_id, today)
    conn.execute(
        """
        UPDATE savings_reminders
        SET last_triggered_date = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ?
        """,
        (today.isoformat(), user_id),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM savings_reminders WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return _format_reminder_state(updated, today)


def set_savings_reminder_linked_goal(
    conn: sqlite3.Connection,
    user_id: int,
    goal_id: int | None,
    client_date: str | None = None,
) -> dict:
    today = parse_local_date(client_date)
    _ensure_row(conn, user_id, today)
    conn.execute(
        """
        UPDATE savings_reminders
        SET linked_goal_id = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ?
        """,
        (goal_id, user_id),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM savings_reminders WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return _format_reminder_state(updated, today)


def mark_savings_reminder_saved_today(
    conn: sqlite3.Connection,
    user_id: int,
    client_date: str | None = None,
) -> dict:
    today = parse_local_date(client_date)
    row = _ensure_row(conn, user_id, today)
    state = _format_reminder_state(row, today)
    if not state["already_saved_today"]:
        new_total = round(state["total_saved"] + state["suggested_amount"], 2)
        conn.execute(
            """
            UPDATE savings_reminders
            SET last_saved_date = ?,
                last_triggered_date = COALESCE(last_triggered_date, ?),
                total_saved = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = ?
            """,
            (today.isoformat(), today.isoformat(), new_total, user_id),
        )
        conn.commit()
    updated = conn.execute(
        "SELECT * FROM savings_reminders WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return _format_reminder_state(updated, today)


def reset_savings_reminder(
    conn: sqlite3.Connection,
    user_id: int,
    client_date: str | None = None,
) -> dict:
    today = parse_local_date(client_date)
    _ensure_row(conn, user_id, today)
    conn.execute(
        """
        UPDATE savings_reminders
        SET start_date = ?,
            last_triggered_date = NULL,
            last_saved_date = NULL,
            total_saved = 0.0,
            updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ?
        """,
        (today.isoformat(), user_id),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM savings_reminders WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return _format_reminder_state(updated, today)
