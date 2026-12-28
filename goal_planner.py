import datetime as dt
import json
import math
import os
import re
import sqlite3
import uuid
import requests

GOAL_CATEGORIES = [
    "Laptop & Gadgets",
    "Phone",
    "College Fees",
    "Travel",
    "Emergency Fund",
    "Vehicle",
    "Home & Appliances",
    "General",
]

VALID_STRATEGY_KEYS = {
    "steady_deadline",
    "fast_track",
    "challenge_boost",
    "extended_comfort",
}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
AVG_DAYS_PER_MONTH = 30.4375


def init_savings_goals_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS savings_goals (
            goal_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'General',
            target_amount REAL NOT NULL,
            saved_amount REAL NOT NULL DEFAULT 0.0,
            deadline TEXT NOT NULL,
            recommended_strategy_key TEXT DEFAULT NULL,
            recommended_strategy_name TEXT DEFAULT NULL,
            strategy_reasoning TEXT DEFAULT NULL,
            actionable_tips_json TEXT DEFAULT '[]',
            strategy_source TEXT NOT NULL DEFAULT 'local_context_fallback',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS savings_goal_challenge_credits (
            credit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            goal_id INTEGER NOT NULL,
            credit_date TEXT NOT NULL,
            amount REAL NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, credit_date),
            FOREIGN KEY (user_id) REFERENCES users (user_id),
            FOREIGN KEY (goal_id) REFERENCES savings_goals (goal_id)
        )
        """
    )


def _fmt_inr(val: float) -> str:
    num = float(val or 0.0)
    if abs(num - round(num)) < 0.005:
        return f"₹{round(num):,.0f}"
    return f"₹{num:,.2f}"


def _extract_json_object(text: str) -> dict | None:
    if not text:
        return None
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        start = text.find("{", idx)
        if start == -1:
            return None
        try:
            obj, _ = decoder.raw_decode(text[start:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        idx = start + 1
    return None


def validate_goal_inputs(
    name: str,
    category: str,
    target_amount_raw,
    saved_amount_raw,
    deadline_raw: str,
) -> dict:
    clean_name = str(name or "").strip()[:80]
    if len(clean_name) < 2:
        raise ValueError("Goal name must be at least 2 characters.")

    clean_category = str(category or "General").strip()[:40] or "General"

    try:
        target_amount = float(str(target_amount_raw).replace(",", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        raise ValueError("Target amount must be a valid number.")
    if target_amount <= 0 or target_amount > 100_000_000:
        raise ValueError("Target amount must be greater than ₹0.")

    if saved_amount_raw in (None, ""):
        saved_amount = 0.0
    else:
        try:
            saved_amount = float(str(saved_amount_raw).replace(",", "").replace("₹", "").strip())
        except (TypeError, ValueError):
            raise ValueError("Amount already saved must be a valid number.")
    if saved_amount < 0 or saved_amount > 100_000_000:
        raise ValueError("Amount already saved cannot be negative.")

    clean_deadline = str(deadline_raw or "").strip()
    if not DATE_RE.match(clean_deadline):
        raise ValueError("Deadline must be in YYYY-MM-DD format.")
    try:
        dt.date.fromisoformat(clean_deadline)
    except ValueError:
        raise ValueError("Please enter a valid calendar date for the deadline.")

    return {
        "name": clean_name,
        "category": clean_category,
        "target_amount": round(target_amount, 2),
        "saved_amount": round(saved_amount, 2),
        "deadline": clean_deadline,
    }


def _arithmetic_sum(first_term: float, count: int, increment: float) -> float:
    if count <= 0:
        return 0.0
    return count * first_term + increment * count * (count - 1) / 2.0


def _challenge_schedule_stats(remaining: float, first_step: float, increment: float) -> dict:
    """Exact cumulative schedule for an increasing daily savings challenge."""
    if remaining <= 0:
        return {
            "days_needed": 0,
            "first_step": round(max(0.0, first_step), 2),
            "daily_increment": round(max(0.0, increment), 2),
            "total_contributions": 0.0,
            "uncapped_schedule_total": 0.0,
            "peak_daily_amount": 0.0,
            "first_30_days_total": 0.0,
            "peak_30_days_total": 0.0,
            "average_daily": 0.0,
        }

    s = max(1.0, float(first_step or 50.0))
    inc = max(0.0, float(increment or 0.0))

    if inc == 0:
        days = int(math.ceil(remaining / s))
        uncapped = round(days * s, 2)
        month_cap = round(min(remaining, s * 30.0), 2)
        return {
            "days_needed": days,
            "first_step": round(s, 2),
            "daily_increment": 0.0,
            "total_contributions": round(remaining, 2),
            "uncapped_schedule_total": uncapped,
            "peak_daily_amount": round(min(remaining, s), 2),
            "first_30_days_total": month_cap,
            "peak_30_days_total": month_cap,
            "average_daily": round(remaining / max(1, days), 2),
        }

    # Solve n*s + inc*n*(n-1)/2 >= remaining
    a = inc / 2.0
    b = s - inc / 2.0
    disc = max(0.0, b * b + 4.0 * a * remaining)
    n = (-b + math.sqrt(disc)) / (2.0 * a)
    days = max(1, int(math.ceil(n)))
    while days > 1 and _arithmetic_sum(s, days - 1, inc) >= remaining:
        days -= 1
    while _arithmetic_sum(s, days, inc) < remaining:
        days += 1

    uncapped_total = round(_arithmetic_sum(s, days, inc), 2)
    prior_days_sum = _arithmetic_sum(s, days - 1, inc)
    final_day_needed = round(max(0.0, remaining - prior_days_sum), 2)
    peak_daily_raw = round(s + (days - 1) * inc, 2)
    # If final day only needs a partial amount, peak is still capped accurately by max of previous full day or final needed
    prev_full_day = round(s + (days - 2) * inc, 2) if days >= 2 else 0.0
    peak_daily_capped = round(max(prev_full_day, final_day_needed), 2) if days >= 2 else final_day_needed

    first_30_days = min(days, 30)
    first_30_total = round(min(remaining, _arithmetic_sum(s, first_30_days, inc)), 2)

    if days <= 30:
        peak_30_total = round(remaining, 2)
    else:
        prior = _arithmetic_sum(s, days - 30, inc)
        peak_30_total = round(max(0.0, remaining - prior), 2)

    return {
        "days_needed": days,
        "first_step": round(s, 2),
        "daily_increment": round(inc, 2),
        "total_contributions": round(remaining, 2),
        "uncapped_schedule_total": uncapped_total,
        "peak_daily_amount": round(min(peak_daily_raw, peak_daily_capped), 2),
        "first_30_days_total": first_30_total,
        "peak_30_days_total": peak_30_total,
        "average_daily": round(remaining / max(1, days), 2),
    }


def calculate_goal_metrics(
    target_amount: float,
    saved_amount: float,
    deadline_iso: str,
    today: dt.date | None = None,
) -> dict:
    ref_today = today or dt.date.today()
    target = round(max(0.0, float(target_amount or 0.0)), 2)
    saved = round(max(0.0, float(saved_amount or 0.0)), 2)
    remaining = round(max(0.0, target - saved), 2)
    progress_pct = round(min(100.0, (saved / target) * 100.0), 1) if target > 0 else 0.0

    try:
        deadline_date = dt.date.fromisoformat(deadline_iso)
    except ValueError:
        deadline_date = ref_today + dt.timedelta(days=30)

    days_remaining = (deadline_date - ref_today).days
    is_achieved = remaining <= 0.0
    is_overdue = (not is_achieved) and days_remaining < 0

    if is_achieved:
        weeks_rem = 0.0
        months_rem = 0.0
        daily_req = 0.0
        weekly_req = 0.0
        monthly_req = 0.0
        monthly_equiv = 0.0
        full_monthly = None
        is_partial_month = False
        status = "achieved"
    elif is_overdue:
        weeks_rem = 0.0
        months_rem = 0.0
        daily_req = remaining
        weekly_req = remaining
        monthly_req = remaining
        monthly_equiv = remaining
        full_monthly = None
        is_partial_month = True
        status = "overdue"
    else:
        eff_days = max(1, days_remaining)
        weeks_rem = round(eff_days / 7.0, 1)
        months_rem = round(eff_days / AVG_DAYS_PER_MONTH, 1)
        daily_req = round(remaining / eff_days, 2)
        weekly_req = round(remaining / max(1.0, eff_days / 7.0), 2)
        is_partial_month = eff_days < AVG_DAYS_PER_MONTH
        monthly_equiv = round(daily_req * AVG_DAYS_PER_MONTH, 2)
        if is_partial_month:
            monthly_req = remaining
            full_monthly = None
        else:
            monthly_req = round(remaining / (eff_days / AVG_DAYS_PER_MONTH), 2)
            full_monthly = monthly_req
        status = "due_today" if days_remaining == 0 else "active"

    return {
        "target_amount": target,
        "saved_amount": saved,
        "remaining_amount": remaining,
        "progress_pct": progress_pct,
        "days_remaining": days_remaining,
        "days_overdue": abs(days_remaining) if is_overdue else 0,
        "weeks_remaining": weeks_rem,
        "months_remaining": months_rem,
        "daily_required": daily_req,
        "weekly_required": weekly_req,
        "monthly_required": monthly_req,
        "full_monthly_contribution": full_monthly,
        "monthly_equivalent": monthly_equiv,
        "is_partial_month": is_partial_month,
        "is_achieved": is_achieved,
        "is_overdue": is_overdue,
        "status": status,
        "deadline": deadline_date.isoformat(),
        "today_date": ref_today.isoformat(),
    }


def _evaluate_strategy_affordability(
    target: float,
    saved: float,
    remaining: float,
    days_needed: int,
    deadline_date: dt.date,
    ref_today: dt.date,
    month_cash_needed: float,
    peak_monthly_cash: float,
    daily_cash_check: float,
    avail_buffer: float,
    is_overdue: bool,
    is_escalating: bool = False,
) -> dict:
    finish_date = ref_today + dt.timedelta(days=days_needed)
    deadline_gap_days = (finish_date - deadline_date).days
    exceeds_deadline = False if is_overdue else (finish_date > deadline_date)

    daily_buffer = round(avail_buffer / AVG_DAYS_PER_MONTH, 2) if avail_buffer > 0 else 0.0
    check_monthly = round(max(month_cash_needed, peak_monthly_cash), 2)

    # Exact remaining buffer (positive = surplus remaining, negative = over budget)
    buffer_remaining = round(avail_buffer - check_monthly, 2)
    buffer_shortfall = round(max(0.0, check_monthly - avail_buffer), 2)
    exceeds_monthly_cashflow = remaining > 0 and check_monthly > avail_buffer + 0.005

    daily_buffer_remaining = round(daily_buffer - daily_cash_check, 2)
    exceeds_daily_cashflow = remaining > 0 and daily_cash_check > daily_buffer + 0.005

    exceeds_buffer = exceeds_monthly_cashflow or exceeds_daily_cashflow
    buffer_usage_pct = round((check_monthly / avail_buffer) * 100.0, 1) if avail_buffer > 0 else None

    if remaining <= 0:
        affordability_label = "Completed"
        buffer_status_text = f"{_fmt_inr(avail_buffer)} buffer untouched"
    elif exceeds_monthly_cashflow:
        affordability_label = "Over Budget"
        buffer_status_text = f"Over monthly buffer by {_fmt_inr(buffer_shortfall)}"
    elif exceeds_daily_cashflow:
        affordability_label = "Over Daily Cash Flow"
        buffer_status_text = (
            f"{_fmt_inr(buffer_remaining)} monthly left, but peak day exceeds {_fmt_inr(daily_buffer)}/d"
        )
    elif buffer_usage_pct is not None and buffer_usage_pct <= 70.0:
        affordability_label = "Comfortable"
        buffer_status_text = f"{_fmt_inr(buffer_remaining)} remaining"
    else:
        affordability_label = "Tight (Within Buffer)"
        buffer_status_text = f"{_fmt_inr(buffer_remaining)} remaining"

    flags: list[str] = []
    if exceeds_monthly_cashflow:
        if avail_buffer <= 0:
            flags.append("No spendable monthly buffer available")
        else:
            prefix = "Peak 30d" if (is_escalating and peak_monthly_cash > month_cash_needed) else "Monthly need"
            flags.append(f"{prefix} exceeds buffer by {_fmt_inr(buffer_shortfall)}")
    elif exceeds_daily_cashflow and remaining > 0:
        flags.append(f"Peak day ({_fmt_inr(daily_cash_check)}) exceeds {_fmt_inr(daily_buffer)}/d avg buffer")

    if is_overdue:
        flags.append("Deadline already passed")
    elif exceeds_deadline:
        flags.append(f"Finishes {deadline_gap_days}d late")

    if is_escalating and peak_monthly_cash > month_cash_needed:
        flags.append(f"Peak 30d total: {_fmt_inr(peak_monthly_cash)}")

    saved_after_30 = min(target, saved + min(remaining, month_cash_needed))
    progress_30d_pct = round((saved_after_30 / target) * 100.0, 1) if target > 0 else 100.0

    deadline_status = (
        "completed"
        if remaining <= 0
        else (
            "overdue"
            if is_overdue
            else ("late" if deadline_gap_days > 0 else ("early" if deadline_gap_days < 0 else "on_time"))
        )
    )

    return {
        "finish_date": finish_date.isoformat(),
        "deadline_gap_days": deadline_gap_days,
        "deadline_status": deadline_status,
        "exceeds_deadline": exceeds_deadline,
        "exceeds_monthly_cashflow": exceeds_monthly_cashflow,
        "exceeds_daily_cashflow": exceeds_daily_cashflow,
        "exceeds_buffer": exceeds_buffer,
        "daily_buffer_budget": daily_buffer,
        "daily_buffer_remaining": daily_buffer_remaining,
        "buffer_remaining": buffer_remaining,
        "buffer_shortfall": buffer_shortfall,
        "buffer_gap": buffer_shortfall,
        "buffer_status_text": buffer_status_text,
        "buffer_usage_pct": buffer_usage_pct,
        "affordability_label": affordability_label,
        "feasible": (not exceeds_buffer) and (not exceeds_deadline) and (not is_overdue),
        "within_buffer": not exceeds_buffer,
        "flags": flags,
        "progress_after_30_days_pct": progress_30d_pct,
    }


def build_predefined_strategies(
    metrics: dict,
    ctx: dict,
    reminder: dict | None = None,
    today: dt.date | None = None,
) -> list[dict]:
    ref_today = today or dt.date.today()
    target = float(metrics["target_amount"])
    saved = float(metrics["saved_amount"])
    remaining = float(metrics["remaining_amount"])
    avail_buffer = round(max(0.0, float(ctx.get("available_budget") or 0.0)), 2)

    try:
        deadline_date = dt.date.fromisoformat(metrics.get("deadline") or ref_today.isoformat())
    except ValueError:
        deadline_date = ref_today + dt.timedelta(days=30)

    rem_info = reminder or {}
    ch_inc = float(rem_info.get("daily_increment") if rem_info.get("daily_increment") is not None else 50.0)
    if rem_info.get("already_saved_today"):
        ch_next_step = float(rem_info.get("next_amount") or rem_info.get("start_amount") or 50.0)
    else:
        ch_next_step = float(rem_info.get("suggested_amount") or rem_info.get("start_amount") or 50.0)

    if metrics["is_achieved"]:
        return [
            {
                "key": "steady_deadline",
                "name": "Goal Completed",
                "summary": "Target reached — no further saving required.",
                "daily_amount": 0.0,
                "weekly_amount": 0.0,
                "monthly_amount": 0.0,
                "full_monthly_contribution": None,
                "monthly_equivalent": 0.0,
                "peak_monthly_amount": 0.0,
                "is_partial_month": False,
                "monthly_label_type": "completed",
                "days_needed": 0,
                "finish_date": ref_today.isoformat(),
                "deadline_gap_days": 0,
                "deadline_status": "completed",
                "exceeds_deadline": False,
                "exceeds_monthly_cashflow": False,
                "exceeds_daily_cashflow": False,
                "exceeds_buffer": False,
                "daily_buffer_budget": round(avail_buffer / AVG_DAYS_PER_MONTH, 2),
                "daily_buffer_remaining": round(avail_buffer / AVG_DAYS_PER_MONTH, 2),
                "buffer_remaining": avail_buffer,
                "buffer_shortfall": 0.0,
                "buffer_gap": 0.0,
                "buffer_status_text": f"{_fmt_inr(avail_buffer)} buffer untouched",
                "buffer_usage_pct": 0.0,
                "affordability_label": "Completed",
                "feasible": True,
                "within_buffer": True,
                "flags": [],
                "progress_after_30_days_pct": 100.0,
            }
        ]

    eff_days = max(1, int(metrics["days_remaining"])) if not metrics["is_overdue"] else 30

    # 1. Balanced Deadline Plan
    s1_daily = round(remaining / eff_days, 2)
    s1_weekly = round(remaining / max(1.0, eff_days / 7.0), 2)
    s1_partial = eff_days < AVG_DAYS_PER_MONTH
    s1_monthly_equiv = round(s1_daily * AVG_DAYS_PER_MONTH, 2)
    s1_monthly_cash = remaining if s1_partial else round(remaining / (eff_days / AVG_DAYS_PER_MONTH), 2)
    s1_val = _evaluate_strategy_affordability(
        target, saved, remaining, eff_days, deadline_date, ref_today,
        s1_monthly_cash, s1_monthly_cash, s1_daily, avail_buffer, metrics["is_overdue"],
    )

    # 2. Aggressive Fast-Track (~25% sooner)
    fast_days = max(1, int(round(eff_days * 0.75)))
    s2_daily = round(remaining / fast_days, 2)
    s2_weekly = round(remaining / max(1.0, fast_days / 7.0), 2)
    s2_partial = fast_days < AVG_DAYS_PER_MONTH
    s2_monthly_equiv = round(s2_daily * AVG_DAYS_PER_MONTH, 2)
    s2_monthly_cash = remaining if s2_partial else round(remaining / (fast_days / AVG_DAYS_PER_MONTH), 2)
    s2_val = _evaluate_strategy_affordability(
        target, saved, remaining, fast_days, deadline_date, ref_today,
        s2_monthly_cash, s2_monthly_cash, s2_daily, avail_buffer, metrics["is_overdue"],
    )

    # 3. Daily Challenge Boost (cumulative arithmetic progression from real next step!)
    ch = _challenge_schedule_stats(remaining, ch_next_step, ch_inc)
    ch_days = ch["days_needed"]
    ch_partial = ch_days < AVG_DAYS_PER_MONTH
    ch_val = _evaluate_strategy_affordability(
        target, saved, remaining, ch_days, deadline_date, ref_today,
        ch["first_30_days_total"], ch["peak_30_days_total"], ch["peak_daily_amount"],
        avail_buffer, metrics["is_overdue"], is_escalating=(ch_inc > 0 and ch_days > 1),
    )

    # 4. Extended Comfort Plan (caps monthly saving at 65% of available buffer)
    if avail_buffer >= 500:
        comfort_monthly = round(min(s1_monthly_cash, max(500.0, avail_buffer * 0.65)), 2)
    else:
        comfort_monthly = round(min(s1_monthly_cash, max(500.0, remaining / 12.0)), 2)
    comfort_monthly = max(1.0, min(remaining, comfort_monthly))
    comfort_days = max(1, int(math.ceil((remaining / comfort_monthly) * AVG_DAYS_PER_MONTH)))
    comfort_daily = round(remaining / comfort_days, 2)
    comfort_weekly = round(remaining / max(1.0, comfort_days / 7.0), 2)
    comfort_partial = comfort_days < AVG_DAYS_PER_MONTH
    comfort_monthly_equiv = round(comfort_daily * AVG_DAYS_PER_MONTH, 2)
    comfort_val = _evaluate_strategy_affordability(
        target, saved, remaining, comfort_days, deadline_date, ref_today,
        comfort_monthly, comfort_monthly, comfort_daily, avail_buffer, metrics["is_overdue"],
    )

    return [
        {
            "key": "steady_deadline",
            "name": "Balanced Deadline Plan",
            "summary": (
                f"Equal deposits over {eff_days}d to hit your deadline."
                if not metrics["is_overdue"]
                else "30-day catch-up recovery plan (deadline passed)."
            ),
            "daily_amount": s1_daily,
            "weekly_amount": s1_weekly,
            "monthly_amount": s1_monthly_cash,
            "full_monthly_contribution": None if s1_partial else s1_monthly_cash,
            "monthly_equivalent": s1_monthly_equiv,
            "peak_monthly_amount": s1_monthly_cash,
            "is_partial_month": s1_partial,
            "monthly_label_type": "partial_month_due" if s1_partial else "full_monthly",
            "days_needed": eff_days,
            **s1_val,
        },
        {
            "key": "fast_track",
            "name": "Aggressive Fast-Track",
            "summary": f"Finish ~25% faster ({fast_days}d) with higher deposits.",
            "daily_amount": s2_daily,
            "weekly_amount": s2_weekly,
            "monthly_amount": s2_monthly_cash,
            "full_monthly_contribution": None if s2_partial else s2_monthly_cash,
            "monthly_equivalent": s2_monthly_equiv,
            "peak_monthly_amount": s2_monthly_cash,
            "is_partial_month": s2_partial,
            "monthly_label_type": "partial_month_due" if s2_partial else "full_monthly",
            "days_needed": fast_days,
            **s2_val,
        },
        {
            "key": "challenge_boost",
            "name": "Daily Challenge Boost",
            "summary": (
                f"Cumulative ramp: start {_fmt_inr(ch['first_step'])}, +{_fmt_inr(ch['daily_increment'])}/d "
                f"over {ch_days}d (total {_fmt_inr(ch['total_contributions'])})."
            ),
            "daily_amount": ch["average_daily"],
            "weekly_amount": round(min(remaining, ch["first_30_days_total"] / max(1.0, min(ch_days, 30) / 7.0)), 2),
            "monthly_amount": ch["first_30_days_total"],
            "full_monthly_contribution": None,
            "monthly_equivalent": round(ch["average_daily"] * AVG_DAYS_PER_MONTH, 2),
            "peak_monthly_amount": ch["peak_30_days_total"],
            "first_step_amount": ch["first_step"],
            "daily_increment": ch["daily_increment"],
            "total_contributions": ch["total_contributions"],
            "uncapped_schedule_total": ch["uncapped_schedule_total"],
            "average_daily_amount": ch["average_daily"],
            "peak_daily_amount": ch["peak_daily_amount"],
            "first_30_days_total": ch["first_30_days_total"],
            "peak_30_days_total": ch["peak_30_days_total"],
            "is_partial_month": ch_partial,
            "monthly_label_type": "escalating_cumulative" if (ch_inc > 0 and ch_days > 1) else ("partial_month_due" if ch_partial else "full_monthly"),
            "days_needed": ch_days,
            **ch_val,
        },
        {
            "key": "extended_comfort",
            "name": "Extended Comfort Plan",
            "summary": f"Caps outflow at {_fmt_inr(comfort_monthly)}/mo to protect cash flow.",
            "daily_amount": comfort_daily,
            "weekly_amount": comfort_weekly,
            "monthly_amount": comfort_monthly,
            "full_monthly_contribution": None if comfort_partial else comfort_monthly,
            "monthly_equivalent": comfort_monthly_equiv,
            "peak_monthly_amount": comfort_monthly,
            "is_partial_month": comfort_partial,
            "monthly_label_type": "partial_month_due" if comfort_partial else "full_monthly",
            "days_needed": comfort_days,
            **comfort_val,
        },
    ]


def _fallback_strategy_selection(
    goal: dict,
    metrics: dict,
    strategies: list[dict],
    ctx: dict,
    reason: str = "Live Sarvam Prism unavailable.",
) -> dict:
    if metrics["is_achieved"]:
        return {
            "recommended_strategy_key": "steady_deadline",
            "recommended_strategy_name": "Goal Completed",
            "reasoning": f"Congratulations! You have already saved {_fmt_inr(metrics['saved_amount'])} toward {goal['name']}.",
            "actionable_suggestions": [
                "Move the saved funds into a dedicated account so they stay protected.",
                "Create a new savings goal to keep your momentum going.",
            ],
            "source": "local_context_fallback",
            "fallback_reason": reason,
        }

    by_key = {s["key"]: s for s in strategies}
    avail = float(ctx.get("available_budget") or 0.0)
    disc = float(ctx.get("discretionary_spent") or 0.0)

    if by_key["steady_deadline"]["feasible"]:
        pick = by_key["steady_deadline"]
        if (
            by_key["fast_track"]["feasible"]
            and by_key["fast_track"]["buffer_usage_pct"] is not None
            and by_key["fast_track"]["buffer_usage_pct"] <= 65.0
        ):
            pick = by_key["fast_track"]
            why = (
                f"Aggressive Fast-Track keeps {_fmt_inr(pick['buffer_remaining'])} remaining in your "
                f"{_fmt_inr(avail)}/mo buffer while finishing {abs(pick['deadline_gap_days'])}d early ({pick['finish_date']})."
            )
        else:
            why = (
                f"Balanced Deadline Plan meets your {goal['deadline']} deadline with "
                f"{_fmt_inr(pick['buffer_remaining'])} remaining in your {_fmt_inr(avail)}/mo buffer."
            )
    elif by_key["challenge_boost"]["feasible"]:
        pick = by_key["challenge_boost"]
        why = (
            f"Daily Challenge Boost funds {goal['name']} by {pick['finish_date']} with "
            f"{_fmt_inr(pick['buffer_remaining'])} remaining after its peak 30-day cumulative load ({_fmt_inr(pick['peak_monthly_amount'])})."
        )
    else:
        pick = by_key["extended_comfort"]
        if pick["exceeds_buffer"]:
            why = (
                f"No strategy fits comfortably within your {_fmt_inr(avail)}/mo buffer. "
                f"Extended Comfort minimizes pressure ({pick['buffer_status_text']})."
            )
        else:
            why = (
                f"No plan hits {goal['deadline']} inside your {_fmt_inr(avail)}/mo buffer. "
                f"Extended Comfort leaves {_fmt_inr(pick['buffer_remaining'])} remaining and finishes on {pick['finish_date']} "
                f"({pick['deadline_gap_days']}d past deadline)."
            )

    tips = [
        f"Set aside {_fmt_inr(pick['weekly_amount'])}/week on payday so the goal is funded before discretionary spend.",
    ]
    if disc > 0:
        tips.append(
            f"Trimming ~15% of discretionary spending ({_fmt_inr(disc)} MTD) frees roughly {_fmt_inr(disc * 0.15)}/mo."
        )
    if pick.get("exceeds_deadline"):
        tips.append("Consider extending your deadline or adding a lump-sum boost to close the date gap.")
    else:
        tips.append("Link this goal to the Daily Savings Challenge so completed check-ins update saved funds without double-counting.")

    return {
        "recommended_strategy_key": pick["key"],
        "recommended_strategy_name": pick["name"],
        "reasoning": why,
        "actionable_suggestions": tips,
        "source": "local_context_fallback",
        "fallback_reason": reason,
    }


def evaluate_strategies_with_prism(
    goal: dict,
    metrics: dict,
    strategies: list[dict],
    ctx: dict,
    reminder: dict | None = None,
) -> dict:
    if metrics["is_achieved"]:
        return _fallback_strategy_selection(goal, metrics, strategies, ctx, reason="Goal already achieved.")

    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    url = os.getenv("SARVAM_PRISM_URL", "https://api.sarvam.ai/v1/chat/completions").strip()
    model = os.getenv("SARVAM_PRISM_MODEL", "sarvam-105b").strip()
    max_tokens = int(os.getenv("SARVAM_GOAL_MAX_TOKENS", "8192"))
    timeout_sec = float(os.getenv("SARVAM_GOAL_TIMEOUT_SEC", "65"))

    if not api_key:
        print("[Goal Planner Prism fallback] Missing SARVAM_API_KEY.")
        return _fallback_strategy_selection(goal, metrics, strategies, ctx, reason="SARVAM_API_KEY is not configured.")

    strategy_map = {s["key"]: s for s in strategies}
    compact_strategies = [
        {
            "key": s["key"],
            "name": s["name"],
            "daily_cash_needed": s.get("peak_daily_amount", s["daily_amount"]),
            "monthly_cash_needed": s["monthly_amount"],
            "peak_30_day_cash_needed": s["peak_monthly_amount"],
            "monthly_equivalent_run_rate": s["monthly_equivalent"],
            "is_partial_month": s["is_partial_month"],
            "buffer_remaining_exact_inr": s["buffer_remaining"],
            "buffer_status": s["buffer_status_text"],
            "days_needed": s["days_needed"],
            "finish_date": s["finish_date"],
            "deadline_gap_days": s["deadline_gap_days"],
            "exceeds_buffer": s["exceeds_buffer"],
            "exceeds_deadline": s["exceeds_deadline"],
            "feasible": s["feasible"],
            "affordability_label": s["affordability_label"],
            "flags": s["flags"],
        }
        for s in strategies
    ]
    compact_ctx = {
        "monthly_income": ctx.get("monthly_income"),
        "essential_expenses": ctx.get("essential_expenses"),
        "discretionary_spent": ctx.get("discretionary_spent"),
        "existing_monthly_savings_goal": ctx.get("savings_goal"),
        "available_buffer": ctx.get("available_budget"),
        "top_categories": (ctx.get("category_totals") or [])[:4],
    }
    compact_goal = {
        "name": goal["name"],
        "category": goal["category"],
        "target_amount": metrics["target_amount"],
        "saved_amount": metrics["saved_amount"],
        "remaining_amount": metrics["remaining_amount"],
        "deadline": goal["deadline"],
        "days_remaining": metrics["days_remaining"],
        "is_overdue": metrics["is_overdue"],
    }

    system_prompt = (
        "You are SpendWise's Sarvam Prism savings strategist. Pick the BEST predefined strategy "
        "using the exact Python-verified fields. Strongly prefer feasible=true strategies "
        "(must NOT exceed buffer or deadline). NEVER say 'zero gap' — always cite the exact "
        "buffer_remaining_exact_inr (e.g. '₹25.91 remaining') or shortfall amount! "
        "Do NOT invent or modify any numbers. Minimize internal reasoning and return ONLY raw JSON:\n"
        '{"recommended_strategy_key":"steady_deadline|fast_track|challenge_boost|extended_comfort",'
        '"reasoning":"1-2 concise sentences citing exact remaining buffer and deadline status",'
        '"actionable_suggestions":["tip 1","tip 2","tip 3"]}'
    )

    headers = {
        "api-subscription-key": api_key,
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    base_body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": json.dumps({
                    "goal": compact_goal,
                    "financial_context": compact_ctx,
                    "predefined_strategies": compact_strategies,
                }),
            },
        ],
    }

    try:
        body_with_effort = {**base_body, "reasoning_effort": "low"}
        resp = requests.post(url, headers=headers, json=body_with_effort, timeout=timeout_sec)
        if resp.status_code == 400:
            resp = requests.post(url, headers=headers, json=base_body, timeout=timeout_sec)
        resp.raise_for_status()

        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        finish_reason = choice.get("finish_reason")
        msg = choice.get("message") or {}
        content = (msg.get("content") or "").strip()
        reasoning_fallback = (msg.get("reasoning_content") or "").strip()

        parsed = _extract_json_object(content)
        if not parsed and finish_reason != "length":
            parsed = _extract_json_object(reasoning_fallback)

        if not parsed:
            print("[Goal Planner Prism fallback] Could not parse JSON. finish_reason:", finish_reason)
            return _fallback_strategy_selection(goal, metrics, strategies, ctx, reason="Unreadable Prism response.")

        rec_key = str(parsed.get("recommended_strategy_key") or "").strip()
        if rec_key not in strategy_map:
            return _fallback_strategy_selection(goal, metrics, strategies, ctx, reason="Invalid strategy key from Prism.")

        pick = strategy_map[rec_key]
        tips_raw = parsed.get("actionable_suggestions")
        tips = [
            str(t).strip()[:220]
            for t in (tips_raw if isinstance(tips_raw, list) else [])
            if str(t).strip()
        ][:4]
        if not tips:
            tips = [f"Set aside {_fmt_inr(pick['weekly_amount'])}/week to stay on track for {goal['name']}."]

        return {
            "recommended_strategy_key": pick["key"],
            "recommended_strategy_name": pick["name"],
            "reasoning": str(parsed.get("reasoning") or "").strip()[:360]
            or f"{pick['name']} ({pick['buffer_status_text']}).",
            "actionable_suggestions": tips,
            "source": "sarvam_prism",
            "fallback_reason": None,
        }
    except requests.Timeout:
        print("[Goal Planner Prism fallback] Request timed out.")
        return _fallback_strategy_selection(goal, metrics, strategies, ctx, reason="Sarvam Prism request timed out.")
    except Exception as err:
        print(f"[Goal Planner Prism fallback] {type(err).__name__}: {err}")
        return _fallback_strategy_selection(
            goal, metrics, strategies, ctx, reason=f"Sarvam Prism failed ({type(err).__name__})."
        )


def get_unallocated_challenge_funds(
    conn: sqlite3.Connection,
    user_id: int,
    reminder: dict | None,
) -> float:
    init_savings_goals_table(conn)
    total_challenge = round(float((reminder or {}).get("total_saved") or 0.0), 2)
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM savings_goal_challenge_credits WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    already_allocated = round(float(row["total"] or 0.0), 2) if row else 0.0
    return round(max(0.0, total_challenge - already_allocated), 2)


def allocate_unallocated_challenge_funds(
    conn: sqlite3.Connection,
    user_id: int,
    goal_id: int,
    reminder: dict | None,
    amount_raw=None,
) -> dict:
    """Safely allocate already-saved Daily Challenge funds to a goal with zero double-counting."""
    init_savings_goals_table(conn)
    available = get_unallocated_challenge_funds(conn, user_id, reminder)
    if available <= 0:
        return {"allocated": False, "allocated_amount": 0.0, "unallocated_remaining": 0.0, "reason": "no_unallocated_funds"}

    goal_row = conn.execute(
        "SELECT goal_id, name, target_amount, saved_amount FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    if not goal_row:
        return {"allocated": False, "allocated_amount": 0.0, "unallocated_remaining": available, "reason": "goal_not_found"}

    goal_remaining = round(max(0.0, float(goal_row["target_amount"]) - float(goal_row["saved_amount"])), 2)
    if goal_remaining <= 0:
        return {"allocated": False, "allocated_amount": 0.0, "unallocated_remaining": available, "goal_name": goal_row["name"], "reason": "goal_already_achieved"}

    requested = available
    if amount_raw not in (None, ""):
        try:
            req_val = float(str(amount_raw).replace(",", "").replace("₹", "").strip())
            if req_val <= 0:
                raise ValueError()
            requested = min(available, req_val)
        except (TypeError, ValueError):
            raise ValueError("Allocation amount must be a valid positive number.")

    effective = round(min(requested, goal_remaining, available), 2)
    if effective <= 0:
        return {"allocated": False, "allocated_amount": 0.0, "unallocated_remaining": available, "reason": "zero_amount"}

    credit_key = f"alloc:{dt.date.today().isoformat()}:{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO savings_goal_challenge_credits (user_id, goal_id, credit_date, amount) VALUES (?, ?, ?, ?)",
        (user_id, goal_id, credit_key, effective),
    )
    new_saved = round(float(goal_row["saved_amount"]) + effective, 2)
    conn.execute(
        "UPDATE savings_goals SET saved_amount = ?, updated_at = CURRENT_TIMESTAMP WHERE goal_id = ? AND user_id = ?",
        (new_saved, goal_id, user_id),
    )
    conn.commit()
    leftover = get_unallocated_challenge_funds(conn, user_id, reminder)
    return {
        "allocated": True,
        "allocated_amount": effective,
        "unallocated_remaining": leftover,
        "goal_id": goal_row["goal_id"],
        "goal_name": goal_row["name"],
        "reason": "allocated",
    }


def apply_challenge_credit_to_goal(
    conn: sqlite3.Connection,
    user_id: int,
    goal_id: int,
    credit_date_iso: str,
    amount: float,
) -> dict:
    """Idempotently credit a completed Daily Challenge day to one linked goal."""
    init_savings_goals_table(conn)
    clean_amt = round(max(0.0, float(amount or 0.0)), 2)
    if clean_amt <= 0:
        return {"credited": False, "credited_amount": 0.0, "reason": "zero_amount"}

    goal_row = conn.execute(
        "SELECT goal_id, name, target_amount, saved_amount FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    if not goal_row:
        return {"credited": False, "credited_amount": 0.0, "reason": "goal_not_found"}

    remaining = round(max(0.0, float(goal_row["target_amount"]) - float(goal_row["saved_amount"])), 2)
    if remaining <= 0:
        return {
            "credited": False,
            "credited_amount": 0.0,
            "goal_id": goal_row["goal_id"],
            "goal_name": goal_row["name"],
            "reason": "goal_already_achieved",
        }

    already = conn.execute(
        "SELECT amount, goal_id FROM savings_goal_challenge_credits WHERE user_id = ? AND credit_date = ?",
        (user_id, credit_date_iso),
    ).fetchone()
    if already:
        return {
            "credited": False,
            "credited_amount": 0.0,
            "goal_id": already["goal_id"],
            "goal_name": goal_row["name"],
            "reason": "already_credited_today",
        }

    effective_credit = round(min(clean_amt, remaining), 2)
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO savings_goal_challenge_credits (user_id, goal_id, credit_date, amount)
        VALUES (?, ?, ?, ?)
        """,
        (user_id, goal_id, credit_date_iso, effective_credit),
    )
    if cur.rowcount == 0:
        return {
            "credited": False,
            "credited_amount": 0.0,
            "goal_id": goal_id,
            "goal_name": goal_row["name"],
            "reason": "already_credited_today",
        }

    new_saved = round(float(goal_row["saved_amount"]) + effective_credit, 2)
    conn.execute(
        """
        UPDATE savings_goals
        SET saved_amount = ?, updated_at = CURRENT_TIMESTAMP
        WHERE goal_id = ? AND user_id = ?
        """,
        (new_saved, goal_id, user_id),
    )
    conn.commit()
    return {
        "credited": True,
        "credited_amount": effective_credit,
        "goal_id": goal_row["goal_id"],
        "goal_name": goal_row["name"],
        "reason": "credited",
    }


def _enrich_goal_row(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    ctx: dict,
    reminder: dict | None = None,
) -> dict:
    goal = dict(row)
    metrics = calculate_goal_metrics(goal["target_amount"], goal["saved_amount"], goal["deadline"])
    strategies = build_predefined_strategies(metrics, ctx, reminder=reminder)

    credited_row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS cnt FROM savings_goal_challenge_credits WHERE user_id = ? AND goal_id = ?",
        (goal["user_id"], goal["goal_id"]),
    ).fetchone()
    challenge_credited_total = round(float(credited_row["total"] or 0.0), 2) if credited_row else 0.0
    challenge_credit_count = int(credited_row["cnt"] or 0) if credited_row else 0
    is_linked = bool(reminder and reminder.get("linked_goal_id") == goal["goal_id"])
    unallocated_challenge = get_unallocated_challenge_funds(conn, goal["user_id"], reminder)

    try:
        tips = json.loads(goal.get("actionable_tips_json") or "[]")
        if not isinstance(tips, list):
            tips = []
    except (ValueError, TypeError):
        tips = []

    rec_key = goal.get("recommended_strategy_key")
    valid_keys = {s["key"] for s in strategies}
    if not rec_key or rec_key not in valid_keys:
        fallback = _fallback_strategy_selection(goal, metrics, strategies, ctx)
        rec_key = fallback["recommended_strategy_key"]
        rec_name = fallback["recommended_strategy_name"]
        rec_reason = fallback["reasoning"]
        tips = fallback["actionable_suggestions"]
        source = fallback["source"]
    else:
        rec_name = goal.get("recommended_strategy_name") or next(
            (s["name"] for s in strategies if s["key"] == rec_key), "Balanced Deadline Plan"
        )
        rec_reason = goal.get("strategy_reasoning") or ""
        source = goal.get("strategy_source") or "local_context_fallback"

    rec_strategy = next((s for s in strategies if s["key"] == rec_key), strategies[0] if strategies else None)

    return {
        "goal_id": goal["goal_id"],
        "name": goal["name"],
        "category": goal["category"],
        "target_amount": round(float(goal["target_amount"]), 2),
        "saved_amount": round(float(goal["saved_amount"]), 2),
        "deadline": goal["deadline"],
        "created_at": goal.get("created_at"),
        "updated_at": goal.get("updated_at"),
        "is_linked_to_challenge": is_linked,
        "challenge_credited_total": challenge_credited_total,
        "challenge_credit_count": challenge_credit_count,
        "unallocated_challenge_funds": unallocated_challenge,
        "metrics": metrics,
        "strategies": strategies,
        "recommended_strategy": rec_strategy,
        "recommended_strategy_key": rec_key,
        "recommended_strategy_name": rec_name,
        "strategy_reasoning": rec_reason,
        "actionable_suggestions": tips,
        "strategy_source": source,
    }


def list_savings_goals(
    conn: sqlite3.Connection,
    user_id: int,
    ctx: dict,
    reminder: dict | None = None,
) -> list[dict]:
    init_savings_goals_table(conn)
    rows = conn.execute(
        """
        SELECT * FROM savings_goals
        WHERE user_id = ?
        ORDER BY updated_at DESC, goal_id DESC
        """,
        (user_id,),
    ).fetchall()
    return [_enrich_goal_row(conn, r, ctx, reminder=reminder) for r in rows]


def create_savings_goal(
    conn: sqlite3.Connection,
    user_id: int,
    data: dict,
    ctx: dict,
    reminder: dict | None = None,
) -> dict:
    init_savings_goals_table(conn)
    clean = validate_goal_inputs(
        data.get("name", ""),
        data.get("category", "General"),
        data.get("target_amount"),
        data.get("saved_amount", 0),
        data.get("deadline", ""),
    )
    metrics = calculate_goal_metrics(clean["target_amount"], clean["saved_amount"], clean["deadline"])
    strategies = build_predefined_strategies(metrics, ctx, reminder=reminder)
    eval_res = evaluate_strategies_with_prism(clean, metrics, strategies, ctx, reminder=reminder)

    cur = conn.execute(
        """
        INSERT INTO savings_goals
            (user_id, name, category, target_amount, saved_amount, deadline,
             recommended_strategy_key, recommended_strategy_name, strategy_reasoning,
             actionable_tips_json, strategy_source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            clean["name"],
            clean["category"],
            clean["target_amount"],
            clean["saved_amount"],
            clean["deadline"],
            eval_res["recommended_strategy_key"],
            eval_res["recommended_strategy_name"],
            eval_res["reasoning"],
            json.dumps(eval_res["actionable_suggestions"]),
            eval_res["source"],
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (cur.lastrowid, user_id),
    ).fetchone()
    return _enrich_goal_row(conn, row, ctx, reminder=reminder)


def update_savings_goal(
    conn: sqlite3.Connection,
    user_id: int,
    goal_id: int,
    data: dict,
    ctx: dict,
    reminder: dict | None = None,
) -> dict | None:
    init_savings_goals_table(conn)
    existing = conn.execute(
        "SELECT * FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    if not existing:
        return None

    clean = validate_goal_inputs(
        data.get("name", existing["name"]),
        data.get("category", existing["category"]),
        data.get("target_amount", existing["target_amount"]),
        data.get("saved_amount", existing["saved_amount"]),
        data.get("deadline", existing["deadline"]),
    )
    metrics = calculate_goal_metrics(clean["target_amount"], clean["saved_amount"], clean["deadline"])
    strategies = build_predefined_strategies(metrics, ctx, reminder=reminder)
    eval_res = evaluate_strategies_with_prism(clean, metrics, strategies, ctx, reminder=reminder)

    conn.execute(
        """
        UPDATE savings_goals
        SET name = ?,
            category = ?,
            target_amount = ?,
            saved_amount = ?,
            deadline = ?,
            recommended_strategy_key = ?,
            recommended_strategy_name = ?,
            strategy_reasoning = ?,
            actionable_tips_json = ?,
            strategy_source = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE goal_id = ? AND user_id = ?
        """,
        (
            clean["name"],
            clean["category"],
            clean["target_amount"],
            clean["saved_amount"],
            clean["deadline"],
            eval_res["recommended_strategy_key"],
            eval_res["recommended_strategy_name"],
            eval_res["reasoning"],
            json.dumps(eval_res["actionable_suggestions"]),
            eval_res["source"],
            goal_id,
            user_id,
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    return _enrich_goal_row(conn, row, ctx, reminder=reminder)


def contribute_to_savings_goal(
    conn: sqlite3.Connection,
    user_id: int,
    goal_id: int,
    amount_raw,
    ctx: dict,
    reminder: dict | None = None,
) -> dict | None:
    init_savings_goals_table(conn)
    existing = conn.execute(
        "SELECT * FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    if not existing:
        return None

    try:
        add_amt = float(str(amount_raw).replace(",", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        raise ValueError("Contribution amount must be a valid number.")
    if add_amt <= 0 or add_amt > 100_000_000:
        raise ValueError("Contribution amount must be greater than ₹0.")

    new_saved = round(float(existing["saved_amount"]) + add_amt, 2)
    conn.execute(
        """
        UPDATE savings_goals
        SET saved_amount = ?, updated_at = CURRENT_TIMESTAMP
        WHERE goal_id = ? AND user_id = ?
        """,
        (new_saved, goal_id, user_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    return _enrich_goal_row(conn, row, ctx, reminder=reminder)


def reevaluate_savings_goal(
    conn: sqlite3.Connection,
    user_id: int,
    goal_id: int,
    ctx: dict,
    reminder: dict | None = None,
) -> dict | None:
    init_savings_goals_table(conn)
    existing = conn.execute(
        "SELECT * FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    if not existing:
        return None

    goal_dict = dict(existing)
    metrics = calculate_goal_metrics(goal_dict["target_amount"], goal_dict["saved_amount"], goal_dict["deadline"])
    strategies = build_predefined_strategies(metrics, ctx, reminder=reminder)
    eval_res = evaluate_strategies_with_prism(goal_dict, metrics, strategies, ctx, reminder=reminder)

    conn.execute(
        """
        UPDATE savings_goals
        SET recommended_strategy_key = ?,
            recommended_strategy_name = ?,
            strategy_reasoning = ?,
            actionable_tips_json = ?,
            strategy_source = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE goal_id = ? AND user_id = ?
        """,
        (
            eval_res["recommended_strategy_key"],
            eval_res["recommended_strategy_name"],
            eval_res["reasoning"],
            json.dumps(eval_res["actionable_suggestions"]),
            eval_res["source"],
            goal_id,
            user_id,
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    return _enrich_goal_row(conn, row, ctx, reminder=reminder)


def delete_savings_goal(conn: sqlite3.Connection, user_id: int, goal_id: int) -> bool:
    init_savings_goals_table(conn)
    existing = conn.execute(
        "SELECT goal_id FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    ).fetchone()
    if not existing:
        return False
    conn.execute(
        "UPDATE savings_reminders SET linked_goal_id = NULL WHERE user_id = ? AND linked_goal_id = ?",
        (user_id, goal_id),
    )
    conn.execute(
        "DELETE FROM savings_goal_challenge_credits WHERE user_id = ? AND goal_id = ?",
        (user_id, goal_id),
    )
    conn.execute(
        "DELETE FROM savings_goals WHERE goal_id = ? AND user_id = ?",
        (goal_id, user_id),
    )
    conn.commit()
    return True
