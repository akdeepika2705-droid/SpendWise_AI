import datetime as dt
import json
import os
import re
import requests

SARVAM_STT_URL = os.getenv("SARVAM_STT_URL", "https://api.sarvam.ai/speech-to-text").strip()
SARVAM_SAARAS_MODEL = os.getenv("SARVAM_SAARAS_MODEL", "saaras:v4").strip()
SARVAM_CHAT_URL = os.getenv("SARVAM_PRISM_URL", "https://api.sarvam.ai/v1/chat/completions").strip()
SARVAM_CHAT_MODEL = os.getenv("SARVAM_PRISM_MODEL", "sarvam-105b").strip()

CATEGORY_KEYWORDS = {
    "Groceries": ["மளிகை", "grocery", "groceries", "vegetables", "காய்கறி", "rice", "milk", "பால்", "supermarket"],
    "Eating out": ["hotel", "restaurant", "cafe", "coffee", "tea", "டீ", "காபி", "சாப்பாடு", "lunch", "dinner", "breakfast", "snacks"],
    "Food delivery": ["swiggy", "zomato", "delivery", "food order"],
    "Utilities & Bills": ["electricity", "eb", "bill", "water", "wifi", "internet", "recharge", "மின்சாரம்", "rent", "வாடகை"],
    "Transport": ["auto", "cab", "uber", "ola", "metro", "bus", "petrol", "diesel", "fuel", "பஸ்", "ஆட்டோ"],
    "Unplanned shopping": ["shopping", "clothes", "shoes", "amazon", "flipkart", "mall"],
}

ESSENTIAL_CATEGORIES = {"Groceries", "Utilities & Bills", "Transport"}


def transcribe_voice_audio(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    language_code: str | None = None,
) -> dict:
    if not file_bytes:
        return {"ok": False, "error": "Recorded audio is empty. Please try speaking again."}

    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "error": "SARVAM_API_KEY is not configured in .env."}

    headers = {"api-subscription-key": api_key}
    data = {
        "model": SARVAM_SAARAS_MODEL,
        "mode": "transcribe",
    }
    if language_code and language_code != "auto":
        data["language_code"] = language_code

    files = {
        "file": (
            filename or "voice_expense.webm",
            file_bytes,
            content_type or "audio/webm",
        )
    }

    try:
        resp = requests.post(SARVAM_STT_URL, headers=headers, data=data, files=files, timeout=45)
        resp.raise_for_status()
        payload = resp.json()
        transcript = str(payload.get("transcript") or "").strip()
        detected_lang = str(payload.get("language_code") or language_code or "unknown").strip()

        if not transcript:
            return {
                "ok": False,
                "error": "Could not understand speech clearly. Please speak closer to the mic and retry.",
                "language_code": detected_lang,
            }

        return {
            "ok": True,
            "transcript": transcript,
            "language_code": detected_lang,
            "source": SARVAM_SAARAS_MODEL,
        }
    except requests.Timeout:
        return {"ok": False, "error": "Voice transcription timed out. Please try a shorter clip (under 30s)."}
    except requests.RequestException as err:
        return {"ok": False, "error": f"Sarvam Saaras request failed: {type(err).__name__}."}


def _extract_date(transcript: str, today: dt.date) -> str:
    lower = transcript.lower()
    if "நேற்று முன்தினம்" in transcript or "day before yesterday" in lower:
        return (today - dt.timedelta(days=2)).isoformat()
    if "நேற்று" in transcript or "yesterday" in lower or "kal" in lower:
        return (today - dt.timedelta(days=1)).isoformat()
    if "இன்று" in transcript or "today" in lower or "aaj" in lower:
        return today.isoformat()

    iso_match = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", transcript)
    if iso_match:
        return iso_match.group(1)

    return today.isoformat()


def _extract_amount(transcript: str) -> float | None:
    cleaned = transcript.replace(",", "")
    patterns = [
        r"(?:₹|rs\.?|inr|ரூபாய்|ரூ)\s*(\d+(?:\.\d{1,2})?)",
        r"(\d+(?:\.\d{1,2})?)\s*(?:₹|rs\.?|inr|ரூபாய்|ரூ|rupees?)",
        r"\b(\d+(?:\.\d{1,2})?)\b",
    ]
    for pat in patterns:
        match = re.search(pat, cleaned, flags=re.IGNORECASE)
        if match:
            val = float(match.group(1))
            if val > 0:
                return round(val, 2)
    return None


def _infer_category(transcript: str) -> tuple[str, str]:
    lower = transcript.lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(kw in lower or kw in transcript for kw in keywords):
            tx_type = "essential" if category in ESSENTIAL_CATEGORIES else "expense"
            return category, tx_type
    return "General", "expense"


def _refine_with_llm(transcript: str, draft: dict) -> dict:
    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    if not api_key:
        return draft

    prompt = (
        "Extract expense fields from this transcript as JSON only: "
        '{"amount": number|null, "description": string, "category": string, "tx_type": "expense"|"essential", "date": "YYYY-MM-DD"}. '
        f"Reference today: {draft['date']}."
    )
    try:
        resp = requests.post(
            SARVAM_CHAT_URL,
            headers={
                "api-subscription-key": api_key,
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": SARVAM_CHAT_MODEL,
                "temperature": 0.1,
                "max_tokens": 500,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": transcript},
                ],
            },
            timeout=25,
        )
        resp.raise_for_status()
        content = (((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        match = re.search(r"\{.*\}", content, flags=re.DOTALL)
        if not match:
            return draft
        parsed = json.loads(match.group(0))

        amt = parsed.get("amount")
        if isinstance(amt, (int, float)) and amt > 0:
            draft["amount"] = round(float(amt), 2)
        if isinstance(parsed.get("description"), str) and parsed["description"].strip():
            draft["description"] = parsed["description"].strip()[:80]
        if isinstance(parsed.get("category"), str) and parsed["category"].strip():
            draft["category"] = parsed["category"].strip()[:40]
        if parsed.get("tx_type") in {"expense", "essential"}:
            draft["tx_type"] = parsed["tx_type"]
        if isinstance(parsed.get("date"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", parsed["date"]):
            draft["date"] = parsed["date"]
        draft["parser_source"] = SARVAM_CHAT_MODEL
        return draft
    except Exception:
        return draft


def parse_expense_from_transcript(transcript: str, language_code: str | None = None) -> dict:
    today = dt.date.today()
    amount = _extract_amount(transcript)
    date_iso = _extract_date(transcript, today)
    category, tx_type = _infer_category(transcript)

    description = transcript.strip()[:80]
    if "மளிகை" in transcript:
        description = "மளிகை பொருட்கள் (Groceries)"

    draft = {
        "transcript": transcript.strip(),
        "language_code": language_code or "auto",
        "amount": amount,
        "description": description,
        "category": category,
        "tx_type": tx_type,
        "date": date_iso,
        "missing_amount": amount is None,
        "requires_confirmation": True,
        "parser_source": "local_rules",
    }
    return _refine_with_llm(transcript, draft)