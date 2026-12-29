import json
import os
import requests


def compute_financial_context(conn, user_id: int) -> dict:
    user = conn.execute(
        """
        SELECT monthly_income, monthly_savings_goal, preferred_language
        FROM users WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()

    monthly_income = float(user["monthly_income"] or 0.0) if user else 0.0
    savings_goal = float(user["monthly_savings_goal"] or 5000.0) if user else 5000.0
    language = (user["preferred_language"] or "English") if user else "English"

    rows = conn.execute(
        """
        SELECT tx_type, COALESCE(SUM(amount), 0) AS total
        FROM transactions
        WHERE user_id = ?
          AND strftime('%Y-%m', tx_date) = strftime('%Y-%m', 'now')
        GROUP BY tx_type
        """,
        (user_id,),
    ).fetchall()

    totals = {r["tx_type"]: float(r["total"]) for r in rows}
    logged_income = totals.get("income", 0.0)
    effective_income = logged_income if logged_income > 0 else monthly_income
    essential_expenses = totals.get("essential", 0.0)
    discretionary_spent = totals.get("expense", 0.0)

    available_budget = max(
        0.0, effective_income - essential_expenses - savings_goal - discretionary_spent
    )

    cat_rows = conn.execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS total
        FROM transactions
        WHERE user_id = ?
          AND strftime('%Y-%m', tx_date) = strftime('%Y-%m', 'now')
          AND tx_type IN ('essential', 'expense')
        GROUP BY category
        ORDER BY total DESC
        """,
        (user_id,),
    ).fetchall()

    category_totals = [
        {"category": r["category"], "amount": round(float(r["total"]), 2)}
        for r in cat_rows
    ]

    latest_doc = conn.execute(
        """
        SELECT recurring_json
        FROM document_analyses
        WHERE user_id = ?
        ORDER BY doc_id DESC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()

    recurring_total = 0.0
    if latest_doc and latest_doc["recurring_json"]:
        try:
            rec_items = json.loads(latest_doc["recurring_json"])
            recurring_total = round(
                sum(float(x.get("amount", 0) or 0) for x in rec_items), 2
            )
        except (ValueError, TypeError):
            recurring_total = 0.0

    return {
        "monthly_income": round(effective_income, 2),
        "essential_expenses": round(essential_expenses, 2),
        "discretionary_spent": round(discretionary_spent, 2),
        "savings_goal": round(savings_goal, 2),
        "available_budget": round(available_budget, 2),
        "preferred_language": language,
        "category_totals": category_totals,
        "recurring_total": recurring_total,
    }


def _normalize_probs(wait_p: float, buy_p: float, avoid_p: float) -> dict:
    wait_p = max(0.0, float(wait_p))
    buy_p = max(0.0, float(buy_p))
    avoid_p = max(0.0, float(avoid_p))
    total = wait_p + buy_p + avoid_p
    if total <= 0:
        return {"wait": 70.0, "buy_now": 15.0, "avoid": 15.0}

    w = round((wait_p / total) * 100, 1)
    b = round((buy_p / total) * 100, 1)
    a = round(100.0 - w - b, 1)
    return {"wait": w, "buy_now": b, "avoid": max(0.0, a)}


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


def _fallback_evaluation(
    item_name: str,
    price: float,
    ctx: dict,
    *,
    watchlist_item: dict | None = None,
    goals_summary: dict | None = None,
) -> dict:
    avail = ctx["available_budget"]
    goal = ctx["savings_goal"]
    goals_remaining = float((goals_summary or {}).get("total_remaining") or 0.0)
    active_goals = int((goals_summary or {}).get("active_count") or 0)
    target_note = ""
    if watchlist_item and watchlist_item.get("target_reached"):
        target_note = (
            f" Even though {item_name} hit your target price of ₹{watchlist_item['target_price']:,.0f}, "
        )
    elif watchlist_item and watchlist_item.get("target_price"):
        target_note = (
            f" {item_name} is still ₹{max(0.0, price - watchlist_item['target_price']):,.0f} above "
            f"your ₹{watchlist_item['target_price']:,.0f} watchlist target. "
        )

    goals_note = (
        f" You also have {active_goals} active savings goal(s) needing ₹{goals_remaining:,.0f} more."
        if active_goals > 0 and goals_remaining > 0
        else ""
    )

    if avail <= 0 or price > avail * 1.25:
        probs = _normalize_probs(28, 7, 65)
        rec = "Avoid"
        reason = (
            f"{target_note.strip() + ' ' if target_note else ''}"
            f"₹{price:,.0f} exceeds your remaining buffer (₹{avail:,.0f}) after protecting "
            f"your ₹{goal:,.0f} monthly savings goal.{goals_note}"
        ).strip()
    elif price > avail * 0.5 or (watchlist_item and not watchlist_item.get("target_reached")):
        probs = _normalize_probs(76, 12, 12)
        rec = "Wait"
        reason = (
            f"{target_note.strip() + ' ' if target_note else ''}"
            f"₹{price:,.0f} uses a significant share of your remaining ₹{avail:,.0f} buffer. "
            f"Waiting helps protect your ₹{goal:,.0f} savings goal.{goals_note}"
        ).strip()
    else:
        probs = _normalize_probs(25, 62, 13)
        rec = "Buy now"
        reason = (
            f"{target_note.strip() + ' ' if target_note else ''}"
            f"₹{price:,.0f} fits comfortably inside your ₹{avail:,.0f} remaining budget "
            f"without jeopardizing your ₹{goal:,.0f} savings goal.{goals_note}"
        ).strip()

    return {
        "probabilities": probs,
        "recommendation": rec,
        "reasoning": reason,
        "source": "local_context_fallback",
    }


def evaluate_purchase_with_prism(
    item_name: str,
    price: float,
    ctx: dict,
    *,
    watchlist_item: dict | None = None,
    goals_summary: dict | None = None,
) -> dict:
    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    url = os.getenv("SARVAM_PRISM_URL", "https://api.sarvam.ai/v1/chat/completions").strip()
    model = os.getenv("SARVAM_PRISM_MODEL", "sarvam-105b").strip()

    if not api_key:
        print("[Sarvam Prism] Missing SARVAM_API_KEY; using local fallback.")
        return _fallback_evaluation(
            item_name, price, ctx, watchlist_item=watchlist_item, goals_summary=goals_summary
        )

    system_prompt = (
        "Return ONLY valid JSON with no markdown or extra text: "
        '{"wait":0-100,"buy_now":0-100,"avoid":0-100,'
        '"recommendation":"Wait|Buy now|Avoid","reasoning":"1 short sentence"}. '
        "IMPORTANT: Reaching a watchlist target price does NOT automatically make a purchase affordable; "
        "always weigh available_budget, savings_goal, and active_goals_remaining."
    )
    compact_ctx = {
        "income": ctx.get("monthly_income"),
        "essential": ctx.get("essential_expenses"),
        "discretionary": ctx.get("discretionary_spent"),
        "savings_goal": ctx.get("savings_goal"),
        "available_budget": ctx.get("available_budget"),
    }
    if goals_summary and goals_summary.get("active_count", 0) > 0:
        compact_ctx["active_goals_count"] = goals_summary["active_count"]
        compact_ctx["active_goals_remaining"] = goals_summary["total_remaining"]
    if watchlist_item:
        compact_ctx["watchlist"] = {
            "target_price": watchlist_item.get("target_price"),
            "original_price": watchlist_item.get("original_price"),
            "target_reached": bool(watchlist_item.get("target_reached")),
            "platform": watchlist_item.get("platform"),
        }
    user_prompt = (
        f"Item: {item_name}, Price: INR {price}, Context: {json.dumps(compact_ctx)}"
    )

    try:
        resp = requests.post(
            url,
            headers={
                "api-subscription-key": api_key,
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "temperature": 0.2,
                "max_tokens": 2500,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=35,
        )
        resp.raise_for_status()
        data = resp.json()

        choice = data.get("choices", [{}])[0]
        message = choice.get("message", {})
        content = (message.get("content") or "").strip()
        reasoning_fallback = (message.get("reasoning_content") or "").strip()

        parsed = _extract_json_object(content) or _extract_json_object(reasoning_fallback)
        if not parsed:
            raise ValueError(
                f"No JSON object found in Sarvam response (finish_reason={choice.get('finish_reason')})"
            )

        probs = _normalize_probs(
            parsed.get("wait", 70),
            parsed.get("buy_now", 15),
            parsed.get("avoid", 15),
        )
        rec = parsed.get("recommendation")
        if rec not in {"Wait", "Buy now", "Avoid"}:
            rec = max(
                [("Wait", probs["wait"]), ("Buy now", probs["buy_now"]), ("Avoid", probs["avoid"])],
                key=lambda x: x[1],
            )[0]

        return {
            "probabilities": probs,
            "recommendation": rec,
            "reasoning": str(parsed.get("reasoning", "")).strip()
            or "Evaluated against your monthly budget.",
            "source": "sarvam_prism",
        }
    except Exception as err:
        print(f"[Sarvam Prism fallback] {type(err).__name__}: {err}")
        return _fallback_evaluation(
            item_name, price, ctx, watchlist_item=watchlist_item, goals_summary=goals_summary
        )