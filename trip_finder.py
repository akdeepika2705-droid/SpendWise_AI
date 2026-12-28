import base64
import json
import os
import re
import requests

from sarvam_translator import translate_text

PRICE_DISCLAIMER = (
    "All amounts are AI-estimated planning ranges in INR — live airline and hotel inventory "
    "pricing is not connected. Never treat these figures as verified quotes."
)

TTS_MODEL = os.getenv("SARVAM_TTS_MODEL", "bulbul:v4-flash").strip()
TTS_MAX_CHUNK_CHARS = 2200

TTS_LANGUAGE_CONFIG = {
    "English": {
        "code": "en-IN",
        "speaker": os.getenv("SARVAM_TTS_SPEAKER_EN", "simran_en_conversation").strip(),
        "fallback_speaker": "ishita_en_customer",
        "currency_word": "rupees",
    },
    "Tamil": {
        "code": "ta-IN",
        "speaker": os.getenv("SARVAM_TTS_SPEAKER_TA", "vijay_ta_narration").strip(),
        "fallback_speaker": "gokul_ta_narration",
        "currency_word": "ரூபாய்",
    },
    "Hindi": {
        "code": "hi-IN",
        "speaker": os.getenv("SARVAM_TTS_SPEAKER_HI", "kavya_hi_conversational").strip(),
        "fallback_speaker": "rahul_hi_conversational",
        "currency_word": "रुपये",
    },
}

VALID_MONTHS = {
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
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


def _clean_str(val, max_len: int, default: str = "") -> str:
    text = str(val if val is not None else "").strip()
    return text[:max_len] if text else default


def _to_nonneg_float(val) -> float:
    try:
        num = float(str(val or 0).replace(",", "").replace("₹", "").strip())
        return round(max(0.0, num), 2) if num < 100_000_000 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _clean_list(raw, limit: int = 3, max_len: int = 120) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        s = _clean_str(item, max_len)
        if s:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def _normalize_destination(entry: dict, budget: float) -> dict | None:
    if not isinstance(entry, dict):
        return None
    name = _clean_str(entry.get("name"), 60)
    country = _clean_str(entry.get("country"), 50)
    if not name or not country:
        return None

    raw_costs = entry.get("costs") if isinstance(entry.get("costs"), dict) else {}
    costs = {
        "flight": _to_nonneg_float(raw_costs.get("flight")),
        "hotel": _to_nonneg_float(raw_costs.get("hotel")),
        "food": _to_nonneg_float(raw_costs.get("food")),
        "transport": _to_nonneg_float(raw_costs.get("transport")),
        "activities": _to_nonneg_float(raw_costs.get("activities")),
    }
    total = round(sum(costs.values()), 2)
    if total <= 0:
        return None

    remaining = round(budget - total, 2)
    return {
        "name": name,
        "country": country,
        "tagline": _clean_str(entry.get("tagline"), 120, default="Balanced international getaway"),
        "visa_note": _clean_str(entry.get("visa_note"), 100, default="Check current visa requirements for Indian passports"),
        "best_fit_reason": _clean_str(entry.get("best_fit_reason"), 240),
        "costs": costs,
        "total_estimated_cost": total,
        "remaining_budget": remaining,
        "within_budget": remaining >= 0,
        "highlights": _clean_list(entry.get("highlights"), limit=3, max_len=90),
        "estimate_label": "Estimated (not live quote)",
    }


def _normalize_alternatives(raw_alts) -> list[dict]:
    if not isinstance(raw_alts, list):
        return []
    out: list[dict] = []
    for entry in raw_alts[:3]:
        if not isinstance(entry, dict):
            continue
        dest = _clean_str(entry.get("destination"), 70)
        if not dest:
            continue
        est = _to_nonneg_float(entry.get("estimated_total_inr"))
        out.append({
            "destination": dest,
            "estimated_total_inr": est if est > 0 else None,
            "why_affordable": _clean_str(entry.get("why_affordable"), 200),
            "saving_tip": _clean_str(entry.get("saving_tip"), 180),
        })
    return out


def _build_fallback_trip_plan(query: dict, reason: str) -> dict:
    budget = query["budget"]
    travellers = query["travellers"]
    days = query["duration_days"]
    month = query["travel_month"]
    dep = query["departure_city"]

    return {
        "query": query,
        "is_live_pricing": False,
        "price_disclaimer": PRICE_DISCLAIMER,
        "destinations": [],
        "budget_stretch_advisor": {
            "summary": (
                f"Live Sarvam 105B trip analysis is currently unavailable ({reason}). "
                f"For {travellers} traveller(s) flying from {dep} for {days} days in {month} "
                f"with a ₹{budget:,.0f} planning budget, compare shoulder-season flights and "
                "visa-on-arrival or e-visa hubs across Southeast Asia and the Gulf."
            ),
            "alternatives": [
                {
                    "destination": "Nearby Southeast Asian hubs (e.g., Kuala Lumpur, Bangkok)",
                    "estimated_total_inr": None,
                    "why_affordable": "Frequent low-cost flights from major Indian cities and budget-friendly stays.",
                    "saving_tip": "Compare mid-week departures and book hotels with breakfast included.",
                },
                {
                    "destination": "Short-haul island/city breaks (e.g., Colombo, Muscat)",
                    "estimated_total_inr": None,
                    "why_affordable": "Shorter flying distance often lowers round-trip airfare significantly.",
                    "saving_tip": "Avoid long weekends and peak school-holiday dates.",
                },
            ],
        },
        "voice_summary_en": (
            f"Live trip recommendations from Sarvam 105B are temporarily unavailable. "
            f"Please retry shortly for estimated international options from {dep} within your "
            f"rupee {budget:,.0f} budget for {month}."
        ),
        "source": "local_fallback",
        "model": None,
        "fallback_reason": _clean_str(reason, 180),
    }


def _fmt_inr(amount: float) -> str:
    return f"₹{round(float(amount or 0)):,}"


def _ensure_period(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    return s if s[-1] in ".!?" else f"{s}."


def build_destination_speech_text(
    dest: dict,
    query: dict | None = None,
    index: int | None = None,
    include_note: bool = True,
) -> str:
    """Build an exact, card-matching speech script for one destination."""
    if not isinstance(dest, dict):
        return ""

    name = _clean_str(dest.get("name"), 60)
    country = _clean_str(dest.get("country"), 50)
    if not name or not country:
        return ""

    costs = dest.get("costs") if isinstance(dest.get("costs"), dict) else {}
    flight = _to_nonneg_float(costs.get("flight"))
    hotel = _to_nonneg_float(costs.get("hotel"))
    food = _to_nonneg_float(costs.get("food"))
    transport = _to_nonneg_float(costs.get("transport"))
    activities = _to_nonneg_float(costs.get("activities"))
    total = round(flight + hotel + food + transport + activities, 2)
    if total <= 0:
        total = _to_nonneg_float(dest.get("total_estimated_cost"))

    budget = _to_nonneg_float((query or {}).get("budget"))
    if budget > 0:
        remaining = round(budget - total, 2)
    else:
        remaining = round(float(dest.get("remaining_budget") or 0.0), 2)
    within_budget = remaining >= 0

    parts: list[str] = []
    prefix = f"Option {index}: " if index is not None else ""
    parts.append(f"{prefix}{name}, {country}.")

    tagline = _ensure_period(_clean_str(dest.get("tagline"), 120))
    if tagline:
        parts.append(tagline)

    highlights = _clean_list(dest.get("highlights"), limit=3, max_len=90)
    if highlights:
        parts.append(f"Highlights: {', '.join(highlights)}.")

    visa_note = _ensure_period(_clean_str(dest.get("visa_note"), 100))
    if visa_note:
        parts.append(f"Visa information: {visa_note}")

    parts.append(
        f"Estimated cost breakdown: flights {_fmt_inr(flight)}, "
        f"hotel {_fmt_inr(hotel)}, "
        f"food {_fmt_inr(food)}, "
        f"transport {_fmt_inr(transport)}, "
        f"and activities {_fmt_inr(activities)}."
    )

    if within_budget:
        if budget > 0:
            parts.append(
                f"Total estimated cost is {_fmt_inr(total)}, leaving a remaining balance of "
                f"{_fmt_inr(remaining)} within your {_fmt_inr(budget)} budget."
            )
        else:
            parts.append(
                f"Total estimated cost is {_fmt_inr(total)}, leaving a remaining balance of "
                f"{_fmt_inr(remaining)}."
            )
    else:
        shortfall = abs(remaining)
        if budget > 0:
            parts.append(
                f"Total estimated cost is {_fmt_inr(total)}, which is {_fmt_inr(shortfall)} over "
                f"your {_fmt_inr(budget)} budget."
            )
        else:
            parts.append(
                f"Total estimated cost is {_fmt_inr(total)}, which is {_fmt_inr(shortfall)} over budget."
            )

    best_fit = _ensure_period(_clean_str(dest.get("best_fit_reason"), 240))
    if best_fit:
        parts.append(f"Why it suits your budget: {best_fit}")

    if include_note:
        parts.append("Please note these are estimated planning figures, not live quotes.")

    return " ".join(parts)


def build_all_destinations_speech_text(
    destinations: list[dict],
    query: dict | None = None,
) -> str:
    """Build an exact, card-matching speech script covering all recommended destinations."""
    if not destinations:
        return ""

    q = query if isinstance(query, dict) else {}
    dep = _clean_str(q.get("departure_city"), 60)
    month = _clean_str(q.get("travel_month"), 20)
    travellers = int(q.get("travellers") or 0)
    days = int(q.get("duration_days") or 0)
    budget = _to_nonneg_float(q.get("budget"))

    blocks: list[str] = []
    intro_bits: list[str] = [f"Here are your {len(destinations)} recommended international destinations"]
    if dep:
        intro_bits.append(f"from {dep}")
    if travellers > 0:
        intro_bits.append(f"for {travellers} traveller" + ("s" if travellers != 1 else ""))
    if days > 0:
        intro_bits.append(f"over {days} day" + ("s" if days != 1 else ""))
    if month:
        intro_bits.append(f"in {month}")
    if budget > 0:
        intro_bits.append(f"with a budget of {_fmt_inr(budget)}")
    blocks.append(" ".join(intro_bits) + ".")

    for idx, dest in enumerate(destinations, start=1):
        d_text = build_destination_speech_text(dest, query=q, index=idx, include_note=False)
        if d_text:
            blocks.append(d_text)

    blocks.append("Please note these amounts are estimated planning figures, not live quotes.")
    return "\n\n".join(blocks)


def _build_voice_summary(destinations: list[dict], query: dict, model_summary: str) -> str:
    if destinations:
        return build_all_destinations_speech_text(destinations, query)
    if model_summary:
        return model_summary
    return (
        f"I could not find live destination estimates for {query['travel_month']} from "
        f"{query['departure_city']}. Try increasing your budget or adjusting the trip duration."
    )


def find_trips_with_sarvam(
    budget: float,
    departure_city: str,
    preferences: str,
    travellers: int,
    duration_days: int,
    travel_month: str,
) -> dict:
    clean_city = _clean_str(departure_city, 60)
    if not clean_city:
        raise ValueError("Please enter a departure city.")
    if budget <= 0 or budget > 50_000_000:
        raise ValueError("Please enter a valid positive travel budget in INR.")
    if travellers < 1 or travellers > 20:
        raise ValueError("Number of travellers must be between 1 and 20.")
    if duration_days < 1 or duration_days > 45:
        raise ValueError("Trip duration must be between 1 and 45 days.")

    clean_month = _clean_str(travel_month, 20)
    if clean_month not in VALID_MONTHS:
        raise ValueError("Please select a valid travel month.")

    clean_prefs = _clean_str(preferences, 200, default="balanced sightseeing, food, and culture")
    query = {
        "budget": round(float(budget), 2),
        "departure_city": clean_city,
        "preferences": clean_prefs,
        "travellers": int(travellers),
        "duration_days": int(duration_days),
        "travel_month": clean_month,
    }

    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    url = os.getenv("SARVAM_PRISM_URL", "https://api.sarvam.ai/v1/chat/completions").strip()
    model = os.getenv("SARVAM_PRISM_MODEL", "sarvam-105b").strip()
    max_tokens = int(os.getenv("SARVAM_TRIP_MAX_TOKENS", "8192"))
    timeout_sec = float(os.getenv("SARVAM_TRIP_TIMEOUT_SEC", "75"))

    if not api_key:
        print("[Trip Finder fallback] Missing SARVAM_API_KEY.")
        return _build_fallback_trip_plan(query, "SARVAM_API_KEY is not configured.")

    system_prompt = (
        "Indian international travel planner. Recommend 3 realistic international destinations "
        "from the departure city. All INR costs are rough planning estimates for ALL travellers "
        "combined for the full duration (not live quotes). Minimize internal reasoning. "
        "Output ONLY compact raw JSON (no markdown, no prose):\n"
        '{"destinations":[{"name":"City","country":"Country","tagline":"<=6 words",'
        '"visa_note":"<=5 words","best_fit_reason":"1 short sentence",'
        '"costs":{"flight":0,"hotel":0,"food":0,"transport":0,"activities":0},'
        '"highlights":["h1","h2","h3"]}],'
        '"budget_stretch_advisor":{"summary":"1 short sentence",'
        '"alternatives":[{"destination":"City, Country","estimated_total_inr":0,'
        '"why_affordable":"<=10 words","saving_tip":"<=10 words"}]},'
        '"voice_summary_en":"2 short friendly sentences noting figures are estimates."}'
    )

    headers = {
        "api-subscription-key": api_key,
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    base_body = {
        "model": model,
        "temperature": 0.3,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(query)},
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
                "[Trip Finder fallback] Could not parse JSON.",
                "finish_reason:", finish_reason,
                "preview:", repr(content[:200]),
            )
            return _build_fallback_trip_plan(query, "Sarvam 105B returned an unreadable response.")

        raw_dests = parsed.get("destinations") or []
        destinations = [
            d for d in (_normalize_destination(x, query["budget"]) for x in raw_dests[:4])
            if d is not None
        ]
        if not destinations:
            return _build_fallback_trip_plan(query, "Sarvam 105B returned no valid destination estimates.")

        stretch_raw = parsed.get("budget_stretch_advisor") if isinstance(parsed.get("budget_stretch_advisor"), dict) else {}
        stretch = {
            "summary": _clean_str(
                stretch_raw.get("summary"),
                360,
                default="Consider shoulder-season travel, closer hubs, or shorter stays to stretch your budget further.",
            ),
            "alternatives": _normalize_alternatives(stretch_raw.get("alternatives")),
        }

        voice_summary = _build_voice_summary(
            destinations,
            query,
            _clean_str(parsed.get("voice_summary_en"), 420),
        )

        return {
            "query": query,
            "is_live_pricing": False,
            "price_disclaimer": PRICE_DISCLAIMER,
            "destinations": destinations,
            "budget_stretch_advisor": stretch,
            "voice_summary_en": voice_summary,
            "source": "sarvam_105b",
            "model": model,
            "fallback_reason": None,
        }
    except requests.Timeout:
        print("[Trip Finder fallback] Request timed out.")
        return _build_fallback_trip_plan(query, "Sarvam 105B request timed out.")
    except Exception as err:
        print(f"[Trip Finder fallback] {type(err).__name__}: {err}")
        return _build_fallback_trip_plan(query, f"Sarvam 105B error ({type(err).__name__}).")


def _replace_rupee_symbol_for_tts(text: str, currency_word: str) -> str:
    return re.sub(
        r"₹\s*([\d,]+(?:\.\d+)?)",
        lambda m: f"{m.group(1).replace(',', '')} {currency_word}",
        text,
    )


def _split_tts_chunks(text: str, max_len: int = TTS_MAX_CHUNK_CHARS) -> list[str]:
    clean = text.strip()
    if len(clean) <= max_len:
        return [clean]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        candidate = f"{current} {para}".strip() if current else para
        if len(candidate) <= max_len:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(para) <= max_len:
            current = para
        else:
            for sent in re.split(r"(?<=[.!?])\s+", para):
                sent = sent.strip()
                if not sent:
                    continue
                if len(current) + len(sent) + 1 <= max_len:
                    current = f"{current} {sent}".strip()
                else:
                    if current:
                        chunks.append(current)
                    current = sent[:max_len]
    if current:
        chunks.append(current)
    return chunks


def _translate_preserving_paragraphs(text: str, target_lang: str) -> str:
    if target_lang == "English":
        return text
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    translated = [translate_text(p, target_lang) for p in paragraphs]
    return "\n\n".join(translated)


def synthesize_trip_voice(text: str, language_label: str = "English") -> dict:
    clean_text = str(text or "").strip()[:6000]
    if not clean_text:
        return {"ok": False, "error": "No recommendation text available to read aloud."}

    lang = language_label.strip() if language_label in TTS_LANGUAGE_CONFIG else "English"
    cfg = TTS_LANGUAGE_CONFIG[lang]
    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "error": "SARVAM_API_KEY is not configured in .env."}

    display_text = _translate_preserving_paragraphs(clean_text, lang)
    tts_input = _replace_rupee_symbol_for_tts(display_text, cfg["currency_word"])
    chunks = _split_tts_chunks(tts_input, TTS_MAX_CHUNK_CHARS)

    try:
        from sarvamai import SarvamAI  # type: ignore
    except ImportError:
        return {"ok": False, "error": "sarvamai SDK is not installed."}

    client = SarvamAI(api_subscription_key=api_key)
    last_err = None
    for speaker in (cfg["speaker"], cfg["fallback_speaker"]):
        try:
            audio_bytes_parts: list[bytes] = []
            for chunk in chunks:
                tts_resp = client.text_to_speech.convert(
                    text=chunk,
                    language_code=cfg["code"],
                    speaker=speaker,
                    model=TTS_MODEL,
                    output_audio_codec="mp3",
                )
                audios = getattr(tts_resp, "audios", None)
                if audios is None and isinstance(tts_resp, dict):
                    audios = tts_resp.get("audios")
                if not audios:
                    raise ValueError("Empty audio list returned by Sarvam Bulbul.")
                audio_bytes_parts.append(base64.b64decode(audios[0]))

            combined_b64 = base64.b64encode(b"".join(audio_bytes_parts)).decode("ascii")
            return {
                "ok": True,
                "audio_base64": combined_b64,
                "mime_type": "audio/mpeg",
                "language": lang,
                "language_code": cfg["code"],
                "speaker": speaker,
                "model": TTS_MODEL,
                "chunk_count": len(chunks),
                "spoken_text": display_text,
            }
        except Exception as err:
            last_err = err
            print(f"[Bulbul TTS speaker '{speaker}' retry] {type(err).__name__}: {err}")

    return {
        "ok": False,
        "error": f"Sarvam Bulbul V4 Flash failed ({type(last_err).__name__}: {last_err})",
    }
