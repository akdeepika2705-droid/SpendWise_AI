import json
import math
import os
import requests

DISCRETIONARY_HINTS = {
    "eating out",
    "food delivery",
    "dining",
    "unplanned shopping",
    "shopping",
    "personal care",
    "entertainment",
}

ESSENTIAL_HINTS = {
    "utilities & bills",
    "utilities",
    "bills",
    "groceries",
    "rent",
}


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


def _build_category_lookup(ctx: dict) -> dict[str, float]:
    caps: dict[str, float] = {}
    for entry in ctx.get("category_totals") or []:
        cat = str(entry.get("category") or "").strip()
        if not cat:
            continue
        try:
            amt = max(0.0, float(entry.get("amount") or 0.0))
        except (TypeError, ValueError):
            amt = 0.0
        key = cat.lower()
        caps[key] = round(caps.get(key, 0.0) + amt, 2)
    return caps


def _feasibility_factor(category_lower: str) -> tuple[float, str]:
    if category_lower in DISCRETIONARY_HINTS:
        return 0.30, "High"
    if "sub" in category_lower or "recur" in category_lower:
        return 0.20, "High"
    if category_lower in ESSENTIAL_HINTS:
        return 0.10, "Medium"
    return 0.18, "Medium"


def _deterministic_recommendations(ctx: dict, cat_caps: dict[str, float]) -> list[dict]:
    discretionary = max(0.0, float(ctx.get("discretionary_spent") or 0.0))
    recs: list[dict] = []

    ranked_cats = sorted(cat_caps.items(), key=lambda kv: kv[1], reverse=True)
    used_discretionary_budget = 0.0

    for cat_key, amount in ranked_cats:
        if not math.isfinite(amount) or amount <= 0:
            continue
        factor, priority = _feasibility_factor(cat_key)
        is_disc = cat_key in DISCRETIONARY_HINTS or cat_key not in ESSENTIAL_HINTS

        raw_est = amount * factor
        if is_disc:
            remaining_disc = max(0.0, discretionary - used_discretionary_budget)
            est = round(min(amount * 0.5, remaining_disc * 0.6, raw_est), 2)
            used_discretionary_budget += est
        else:
            est = round(min(amount * 0.15, raw_est), 2)

        if not math.isfinite(est) or est < 50:
            continue

        pct_cut = int(round((est / amount) * 100)) if (amount > 0 and math.isfinite(est / amount)) else 0
        display_cat = cat_key.title() if cat_key != "eating out" else "Eating out"
        recs.append(
            {
                "title": f"Trim {display_cat} spend",
                "category": display_cat,
                "priority": priority,
                "estimated_monthly_savings": est,
                "savings_type": "estimated_potential",
                "action": f"Set a weekly cap on {display_cat} and pause non-essential add-ons.",
                "reason": (
                    f"{display_cat} currently totals ₹{amount:,.0f} this month; a "
                    f"~{pct_cut}% reduction is a realistic starting target."
                ),
            }
        )
        if len(recs) >= 4:
            break

    if not recs and discretionary >= 200:
        est = round(discretionary * 0.2, 2)
        recs.append(
            {
                "title": "Cap discretionary checkouts",
                "category": "Discretionary",
                "priority": "Medium",
                "estimated_monthly_savings": est,
                "savings_type": "estimated_potential",
                "action": "Apply a 48-hour pause before non-essential purchases.",
                "reason": (
                    f"Discretionary spending is ₹{discretionary:,.0f} without itemized categories; "
                    "a 20% pause is an estimated ceiling."
                ),
            }
        )

    return recs


def _validate_and_clamp_recommendations(
    raw_items: list,
    ctx: dict,
    cat_caps: dict[str, float],
) -> list[dict]:
    if not isinstance(raw_items, list):
        return []

    discretionary = max(0.0, float(ctx.get("discretionary_spent") or 0.0))
    total_spend_cap = max(
        0.0,
        float(ctx.get("essential_expenses") or 0.0) + discretionary,
    )
    remaining_disc_pool = discretionary
    remaining_total_pool = total_spend_cap
    validated: list[dict] = []

    for entry in raw_items[:5]:
        if not isinstance(entry, dict):
            continue

        title = str(entry.get("title") or "").strip()[:80]
        category = str(entry.get("category") or "General").strip()[:50]
        action = str(entry.get("action") or "").strip()[:220]
        reason = str(entry.get("reason") or "").strip()[:260]
        if not title or not action:
            continue

        priority_raw = str(entry.get("priority") or "Medium").strip().capitalize()
        priority = priority_raw if priority_raw in {"High", "Medium", "Low"} else "Medium"

        try:
            claimed_savings = float(entry.get("estimated_monthly_savings") or 0.0)
        except (TypeError, ValueError):
            claimed_savings = 0.0

        if claimed_savings <= 0:
            continue

        cat_key = category.lower()
        cat_cap = cat_caps.get(cat_key)

        capped = claimed_savings
        if cat_cap is not None:
            capped = min(capped, cat_cap * 0.65)
        if cat_key in DISCRETIONARY_HINTS or cat_key not in ESSENTIAL_HINTS:
            capped = min(capped, remaining_disc_pool)
        capped = min(capped, remaining_total_pool)
        capped = round(max(0.0, capped), 2)

        if capped <= 0:
            continue

        if cat_key in DISCRETIONARY_HINTS or cat_key not in ESSENTIAL_HINTS:
            remaining_disc_pool = round(max(0.0, remaining_disc_pool - capped), 2)
        remaining_total_pool = round(max(0.0, remaining_total_pool - capped), 2)

        validated.append(
            {
                "title": title,
                "category": category,
                "priority": priority,
                "estimated_monthly_savings": capped,
                "savings_type": "estimated_potential",
                "action": action,
                "reason": reason or "Grounded in your current month-to-date spending snapshot.",
            }
        )

    priority_rank = {"High": 0, "Medium": 1, "Low": 2}
    validated.sort(
        key=lambda r: (priority_rank.get(r["priority"], 1), -r["estimated_monthly_savings"])
    )
    return validated


def _build_watchlist_insights(watchlist_items: list[dict], ctx: dict) -> list[dict]:
    if not watchlist_items:
        return []
    avail = max(0.0, float(ctx.get("available_budget") or 0.0))
    savings_goal = max(0.0, float(ctx.get("savings_goal") or 0.0))
    insights: list[dict] = []

    for item in watchlist_items[:4]:
        name = str(item.get("product_name") or "Tracked item").strip()
        curr = float(item.get("current_price") or 0.0)
        target = float(item.get("target_price") or 0.0)
        reached = bool(item.get("target_reached"))
        if curr <= 0:
            continue

        if reached:
            if curr > avail:
                insights.append(
                    {
                        "product_name": name,
                        "status": "target_reached_over_buffer",
                        "message": (
                            f"{name} reached your target price of ₹{target:,.0f}, but ₹{curr:,.0f} "
                            f"exceeds your current ₹{avail:,.0f} spendable buffer. Consider waiting "
                            f"so you protect your ₹{savings_goal:,.0f} monthly savings commitment."
                        ),
                    }
                )
            else:
                insights.append(
                    {
                        "product_name": name,
                        "status": "target_reached_affordable",
                        "message": (
                            f"{name} is at ₹{curr:,.0f} (your ₹{target:,.0f} target reached) and fits "
                            f"within your ₹{avail:,.0f} spendable buffer—run Before You Buy to confirm."
                        ),
                    }
                )
        else:
            gap = round(max(0.0, curr - target), 2)
            insights.append(
                {
                    "product_name": name,
                    "status": "waiting",
                    "message": (
                        f"You are currently tracking {name} worth ₹{curr:,.0f} with a target price "
                        f"of ₹{target:,.0f} (₹{gap:,.0f} above target). Consider waiting instead of "
                        f"compromising your ₹{savings_goal:,.0f} monthly savings commitment."
                    ),
                }
            )
    return insights


def generate_savings_coaching(ctx: dict, watchlist_items: list[dict] | None = None) -> dict:
    income = max(0.0, float(ctx.get("monthly_income") or 0.0))
    essential = max(0.0, float(ctx.get("essential_expenses") or 0.0))
    discretionary = max(0.0, float(ctx.get("discretionary_spent") or 0.0))
    savings_goal = max(0.0, float(ctx.get("savings_goal") or 0.0))
    recurring_total = max(0.0, float(ctx.get("recurring_total") or 0.0))
    language = str(ctx.get("preferred_language") or "English").strip()
    active_watchlist = list(watchlist_items or [])
    watchlist_insights = _build_watchlist_insights(active_watchlist, ctx)

    cat_caps = _build_category_lookup(ctx)
    has_any_data = (income > 0) or (essential > 0) or (discretionary > 0) or bool(cat_caps)

    if not has_any_data:
        return {
            "insufficient_data": True,
            "message": (
                "Add your monthly income or log at least one expense/receipt to generate "
                "personalized savings recommendations."
            ),
            "recommendations": [],
            "watchlist_insights": watchlist_insights,
            "combined_estimated_monthly_savings": 0.0,
            "guaranteed_savings": 0.0,
            "recurring_overlap_note": (
                f"Recurring bills reference: ₹{recurring_total:,.0f} (kept separate from category totals)."
                if recurring_total > 0
                else "No recurring bills document scanned yet."
            ),
            "prism_used": False,
            "source": "insufficient_data",
        }

    prism_enabled = os.getenv("SARVAM_PRISM_ENABLED", "").strip().lower() in {"1", "true", "yes"}

    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    url = os.getenv("SARVAM_PRISM_URL", "https://api.sarvam.ai/v1/chat/completions").strip()
    model = os.getenv("SARVAM_PRISM_MODEL", "sarvam-105b").strip()
    max_tokens = int(os.getenv("SARVAM_COACH_MAX_TOKENS", "8192"))

    recommendations: list[dict] = []
    source = "local_context_fallback"

    if api_key:
        system_prompt = (
            "You are a concise personal finance coach. Propose up to 3 realistic, "
            "non-overlapping savings tips from the snapshot. Do NOT invent amounts. "
            "Minimize internal reasoning and output ONLY raw JSON: "
            '{"recommendations":[{"title":"...","category":"...","priority":"High|Medium|Low",'
            '"estimated_monthly_savings":number,"action":"...","reason":"..."}]}'
        )
        snapshot_payload = {
            "monthly_income": income,
            "essential_expenses": essential,
            "discretionary_spent": discretionary,
            "savings_goal": savings_goal,
            "available_budget": float(ctx.get("available_budget") or 0.0),
            "recurring_bills_reference_only": recurring_total,
            "watchlist_reference_only": [
                {
                    "product_name": it.get("product_name"),
                    "current_price": it.get("current_price"),
                    "target_price": it.get("target_price"),
                    "target_reached": bool(it.get("target_reached")),
                }
                for it in active_watchlist[:5]
            ],
            "category_totals": (ctx.get("category_totals") or [])[:6],
            "preferred_language": language,
            "max_recommendations": 3,
        }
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
                {"role": "user", "content": json.dumps(snapshot_payload)},
            ],
        }

        try:
            # Try with low reasoning effort if supported; retry without it on 400.
            body_with_effort = {**base_body, "reasoning_effort": "low"}
            resp = requests.post(url, headers=headers, json=body_with_effort, timeout=75)
            if resp.status_code == 400:
                resp = requests.post(url, headers=headers, json=base_body, timeout=75)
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

            if parsed:
                recommendations = _validate_and_clamp_recommendations(
                    parsed.get("recommendations") or [],
                    ctx,
                    cat_caps,
                )
                if recommendations:
                    source = "sarvam_105b"
                else:
                    print("[Savings Coach fallback] Validation filtered out all LLM items:", parsed)
            else:
                print(
                    "[Savings Coach fallback] Could not parse JSON from Sarvam response.",
                    "finish_reason:",
                    finish_reason,
                    "content_preview:",
                    repr(content[:200]),
                )
        except Exception as err:
            print(f"[Savings Coach fallback] {type(err).__name__}: {err}")

    if not recommendations:
        recommendations = _deterministic_recommendations(ctx, cat_caps)
        source = "local_context_fallback"

    combined_estimated = round(
        sum(r["estimated_monthly_savings"] for r in recommendations), 2
    )
    insufficient_data = len(cat_caps) == 0 and discretionary < 200

    overlap_note = (
        f"Recurring bills reference (₹{recurring_total:,.0f}) is excluded from savings sums "
        "to prevent double-counting with category totals."
        if recurring_total > 0
        else "No recurring bills overlap detected."
    )

    return {
        "insufficient_data": insufficient_data,
        "message": (
            "Limited category data available; showing conservative guidance."
            if insufficient_data
            else "Recommendations are estimated potential savings, not guaranteed."
        ),
        "recommendations": recommendations,
        "watchlist_insights": watchlist_insights,
        "combined_estimated_monthly_savings": combined_estimated,
        "guaranteed_savings": 0.0,
        "recurring_overlap_note": overlap_note,
        "prism_used": bool(prism_enabled and api_key),
        "source": source,
    }