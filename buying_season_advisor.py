import datetime as dt
import json
import os
import requests

DISCLAIMER_TEXT = (
    "Prices, discounts, and sale dates vary by brand, region, and stock and are not guaranteed. "
    "Verify current offers and total warranty cost before purchasing."
)

VALID_TIMING_SIGNALS = {"Wait", "Monitor", "Good window"}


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


def _clean_str(value, max_len: int, default: str = "") -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    return text[:max_len]


def _clean_tips(raw_tips) -> list[str]:
    if not isinstance(raw_tips, list):
        return []
    tips: list[str] = []
    for item in raw_tips:
        cleaned = _clean_str(item, 220)
        if cleaned:
            tips.append(cleaned)
        if len(tips) >= 5:
            break
    return tips


def _parse_optional_price(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(str(value).replace(",", "").replace("₹", "").strip())
        if num > 0 and num <= 100_000_000:
            return round(num, 2)
    except (TypeError, ValueError):
        pass
    return None


def _fallback_advice(
    product_name: str,
    current_price: float | None = None,
    reason: str = "Live AI service unavailable.",
) -> dict:
    current_month = dt.date.today().strftime("%B %Y")
    if current_price and current_price > 0:
        target_advice = (
            f"Since you noted ₹{current_price:,.0f}, consider setting a price alert about 10–15% lower "
            "and comparing offers across major Indian sales before buying."
        )
    else:
        target_advice = (
            "Track this product's typical price for 2–4 weeks, then set a realistic target price "
            "at least 10–15% below its regular listing before major Indian sale windows."
        )

    return {
        "product_name": product_name,
        "category": "General Retail",
        "timing_signal": "Monitor",
        "recommended_season": "Major Indian Sale & Off-Peak Windows (e.g., Sep–Nov festive or end-of-season clearance)",
        "demand_summary": (
            f"Automated fallback ({current_month}): live Sarvam 105B seasonal analysis could not be reached. "
            "In India, demand and pricing generally soften during off-peak months and peak during seasonal transitions."
        ),
        "why_wait": (
            "Waiting for off-peak months, new model launches, or major sale events can give sellers "
            "more incentive to offer discounts, exchange bonuses, or no-cost EMI deals."
        ),
        "target_price_advice": target_advice,
        "target_price_inr": None,
        "buying_tips": [
            "Check historical price trends before assuming a sale badge is a true discount.",
            "Compare online marketplaces, official brand stores, and local dealers including warranty terms.",
            "Factor in installation, delivery, or extended warranty charges when comparing final cost.",
            "Retry shortly for a product-specific Sarvam 105B seasonal recommendation.",
        ],
        "disclaimer": DISCLAIMER_TEXT,
        "source": "local_fallback",
        "model": None,
        "fallback_reason": _clean_str(reason, 180),
        "analyzed_month": current_month,
    }


def _normalize_ai_payload(
    parsed: dict,
    product_name: str,
    model: str,
    current_month: str,
) -> dict | None:
    recommended_season = _clean_str(parsed.get("recommended_season"), 140)
    why_wait = _clean_str(parsed.get("why_wait"), 420)
    target_price_advice = _clean_str(parsed.get("target_price_advice"), 320)
    demand_summary = _clean_str(parsed.get("demand_summary"), 360)
    category = _clean_str(parsed.get("category"), 60, default="Consumer Product")
    tips = _clean_tips(parsed.get("buying_tips"))

    if not recommended_season or not why_wait or not target_price_advice:
        return None

    signal_raw = _clean_str(parsed.get("timing_signal"), 20, default="Monitor")
    if signal_raw not in VALID_TIMING_SIGNALS:
        low = signal_raw.lower()
        if "wait" in low:
            signal = "Wait"
        elif "good" in low or "buy" in low or "now" in low:
            signal = "Good window"
        else:
            signal = "Monitor"
    else:
        signal = signal_raw

    target_price_inr = _parse_optional_price(parsed.get("target_price_inr"))

    return {
        "product_name": product_name,
        "category": category,
        "timing_signal": signal,
        "recommended_season": recommended_season,
        "demand_summary": demand_summary or "Seasonal demand in India varies across weather and festive cycles.",
        "why_wait": why_wait,
        "target_price_advice": target_price_advice,
        "target_price_inr": target_price_inr,
        "buying_tips": tips or [
            "Compare prices across multiple retailers before checking out.",
            "Track price drops and exchange offers around major Indian sale events.",
        ],
        "disclaimer": DISCLAIMER_TEXT,
        "source": "sarvam_105b",
        "model": model,
        "fallback_reason": None,
        "analyzed_month": current_month,
    }


def advise_buying_season(
    product_name: str,
    current_price: float | None = None,
) -> dict:
    clean_product = _clean_str(product_name, 100)
    if not clean_product:
        raise ValueError("Please enter a product name.")

    clean_price = _parse_optional_price(current_price)
    current_month = dt.date.today().strftime("%B %Y")

    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    url = os.getenv("SARVAM_PRISM_URL", "https://api.sarvam.ai/v1/chat/completions").strip()
    model = os.getenv("SARVAM_PRISM_MODEL", "sarvam-105b").strip()
    max_tokens = int(os.getenv("SARVAM_SEASON_MAX_TOKENS", "4096"))
    timeout_sec = float(os.getenv("SARVAM_SEASON_TIMEOUT_SEC", "60"))

    if not api_key:
        print("[Buying Season Advisor fallback] Missing SARVAM_API_KEY.")
        return _fallback_advice(clean_product, clean_price, reason="SARVAM_API_KEY is not configured.")

    system_prompt = (
        "You are an Indian consumer purchasing advisor. Analyze the product's category and "
        "seasonal demand cycle in India. Be realistic and concise. Never guarantee prices or exact "
        "sale dates. Minimize internal reasoning and return ONLY valid raw JSON with no markdown:\n"
        '{"category":"short category name",'
        '"timing_signal":"Wait|Monitor|Good window",'
        '"recommended_season":"ideal months/season in India",'
        '"demand_summary":"1-2 concise sentences on Indian seasonal demand",'
        '"why_wait":"1-2 concise sentences explaining why waiting could help",'
        '"target_price_advice":"1 concise sentence recommending a target price strategy",'
        '"target_price_inr":number_or_null,'
        '"buying_tips":["tip 1","tip 2","tip 3","tip 4"]}'
    )

    user_payload = {
        "product": clean_product,
        "market": "India",
        "current_month": current_month,
        "user_observed_price_inr": clean_price,
    }

    headers = {
        "api-subscription-key": api_key,
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    base_body = {
        "model": model,
        "temperature": 0.25,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload)},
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
            print(
                "[Buying Season Advisor fallback] No JSON object parsed.",
                "finish_reason:",
                finish_reason,
                "content_preview:",
                repr(content[:200]),
            )
            return _fallback_advice(
                clean_product,
                clean_price,
                reason="Sarvam 105B returned an unreadable response format.",
            )

        normalized = _normalize_ai_payload(parsed, clean_product, model, current_month)
        if not normalized:
            print("[Buying Season Advisor fallback] Incomplete JSON fields:", parsed)
            return _fallback_advice(
                clean_product,
                clean_price,
                reason="Sarvam 105B returned incomplete recommendation fields.",
            )

        return normalized
    except requests.Timeout:
        print("[Buying Season Advisor fallback] Request timed out.")
        return _fallback_advice(clean_product, clean_price, reason="Sarvam 105B request timed out.")
    except Exception as err:
        print(f"[Buying Season Advisor fallback] {type(err).__name__}: {err}")
        return _fallback_advice(
            clean_product,
            clean_price,
            reason=f"Sarvam 105B request failed ({type(err).__name__}).",
        )
