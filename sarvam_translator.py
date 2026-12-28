import os
import re
import requests

SARVAM_TRANSLATE_URL = os.getenv(
    "SARVAM_TRANSLATE_URL", "https://api.sarvam.ai/translate"
).strip()
MAYURA_MODEL = os.getenv("SARVAM_TRANSLATE_MODEL", "mayura:v1").strip()
SARVAM_TRANSLATE_FALLBACK_MODEL = "sarvam-translate:v1"

LANGUAGE_TO_CODE = {
    "english": "en-IN",
    "tamil": "ta-IN",
    "hindi": "hi-IN",
    "telugu": "te-IN",
    "kannada": "kn-IN",
    "malayalam": "ml-IN",
    "bengali": "bn-IN",
    "gujarati": "gu-IN",
    "marathi": "mr-IN",
    "odia": "od-IN",
    "punjabi": "pa-IN",
}

SUPPORTED_LANGUAGE_LABELS = [
    "English",
    "Tamil",
    "Hindi",
    "Telugu",
    "Kannada",
    "Malayalam",
    "Bengali",
    "Gujarati",
    "Marathi",
    "Odia",
    "Punjabi",
]

_PROTECT_RE = re.compile(
    r"(₹\s?\d[\d,]*(?:\.\d+)?|\b\d{4}-\d{2}-\d{2}\b|\b\d+(?:\.\d+)?%)"
)
_CACHE: dict[tuple[str, str, str], str] = {}


def language_to_code(preferred_language: str | None) -> str:
    key = (preferred_language or "English").strip().lower()
    return LANGUAGE_TO_CODE.get(key, "en-IN")


def _protect_tokens(text: str) -> tuple[str, dict[str, str]]:
    tokens: dict[str, str] = {}

    def _repl(match: re.Match) -> str:
        idx = len(tokens)
        key = f"SWTOK{idx}X"
        tokens[key] = match.group(0)
        return key

    protected = _PROTECT_RE.sub(_repl, text)
    return protected, tokens


def _restore_tokens(text: str, tokens: dict[str, str]) -> str:
    restored = text
    for key, val in tokens.items():
        restored = re.sub(rf"\b{re.escape(key)}\b", val, restored)
        restored = restored.replace(key, val)
    return restored


def _chunk_text(text: str, max_len: int = 900) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks, current = [], ""
    for part in re.split(r"(?<=[.!?])\s+", text):
        if len(current) + len(part) + 1 <= max_len:
            current = f"{current} {part}".strip()
        else:
            if current:
                chunks.append(current)
            current = part[:max_len]
    if current:
        chunks.append(current)
    return chunks


def translate_text(
    text: str,
    target_language: str | None,
    source_language: str = "English",
    mode: str = "modern-colloquial",
) -> str:
    raw = (text or "").strip()
    if not raw:
        return text

    target_code = language_to_code(target_language)
    source_code = language_to_code(source_language)
    if target_code == "en-IN" or target_code == source_code:
        return text

    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    if not api_key:
        return text

    cache_key = (target_code, MAYURA_MODEL, raw)
    if cache_key in _CACHE:
        return _CACHE[cache_key]

    protected, tokens = _protect_tokens(raw)
    headers = {
        "api-subscription-key": api_key,
        "Content-Type": "application/json",
    }

    translated_chunks: list[str] = []
    for chunk in _chunk_text(protected):
        payload = {
            "input": chunk,
            "source_language_code": source_code,
            "target_language_code": target_code,
            "model": MAYURA_MODEL,
            "mode": mode,
            "numerals_format": "international",
        }
        try:
            resp = requests.post(
                SARVAM_TRANSLATE_URL, headers=headers, json=payload, timeout=20
            )
            if resp.status_code == 400 and MAYURA_MODEL != SARVAM_TRANSLATE_FALLBACK_MODEL:
                payload["model"] = SARVAM_TRANSLATE_FALLBACK_MODEL
                payload.pop("mode", None)
                resp = requests.post(
                    SARVAM_TRANSLATE_URL, headers=headers, json=payload, timeout=20
                )
            resp.raise_for_status()
            out = str((resp.json() or {}).get("translated_text") or "").strip()
            translated_chunks.append(out or chunk)
        except Exception as err:
            print(f"[Sarvam Translate fallback] {type(err).__name__}: {err}")
            return text

    final = _restore_tokens(" ".join(translated_chunks).strip(), tokens)
    _CACHE[cache_key] = final
    return final


def translate_fields(obj: dict, fields: list[str], target_language: str | None) -> dict:
    if not isinstance(obj, dict) or language_to_code(target_language) == "en-IN":
        return obj
    out = dict(obj)
    for field in fields:
        val = out.get(field)
        if isinstance(val, str) and val.strip():
            out[field] = translate_text(val, target_language)
    return out