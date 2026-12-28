import base64
import csv
import io
import os
import re
import time
import zipfile
from collections import defaultdict
import requests

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "pdf", "txt", "csv"}
VISION_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}
SARVAM_VISION_MODEL = os.getenv("SARVAM_VISION_MODEL", "sarvam-vision").strip()
SARVAM_VISION_LANGUAGE = os.getenv("SARVAM_VISION_LANGUAGE", "en-IN").strip()

CATEGORY_KEYWORDS = {
    "Groceries": [
        "grocery", "groceries", "supermarket", "dmart", "bigbasket",
        "vegetables", "milk", "rice", "kirana",
    ],
    "Eating out": [
        "restaurant", "cafe", "coffee", "zomato", "swiggy",
        "dining", "lunch", "dinner", "bakery", "pizza",
    ],
    "Personal care": [
        "salon", "pharmacy", "chemist", "shampoo", "serum",
        "soap", "skincare", "cosmetic", "clinic",
    ],
    "Unplanned shopping": [
        "mall", "fashion", "clothes", "shoes", "amazon",
        "flipkart", "myntra", "accessories",
    ],
    "Utilities & Bills": [
        "electricity", "eb bill", "tneb", "water", "broadband",
        "wifi", "recharge", "gas", "rent",
    ],
    "Transport": [
        "uber", "ola", "metro", "bus", "petrol",
        "fuel", "irctc", "auto", "parking",
    ],
}

RECURRING_KEYWORDS = [
    "subscription", "netflix", "spotify", "rent", "emi", "insurance",
    "wifi", "broadband", "electricity", "tneb", "recharge", "plan",
]


def allowed_document(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _categorize_text(label: str) -> str:
    low = label.lower()
    for category, words in CATEGORY_KEYWORDS.items():
        if any(w in low for w in words):
            return category
    return "General"


def _is_recurring(label: str) -> bool:
    low = label.lower()
    return any(w in low for w in RECURRING_KEYWORDS)


def _parse_amount(raw: str | float | int) -> float:
    cleaned = re.sub(r"[^\d.]", "", str(raw or ""))
    if not cleaned:
        return 0.0
    try:
        val = float(cleaned)
        return val if val > 0 else 0.0
    except ValueError:
        return 0.0


def _strip_html_to_text(html_or_md: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html_or_md)
    text = re.sub(r"[ \t]+", " ", text)
    return text


_SUMMARY_LABEL_RE = re.compile(
    r"^(?:grand\s+|sub\s*|net\s+|amount\s+|final\s+|invoice\s+|bill\s+)?total(?:\s+amount|\s+due|\s+payable)?$",
    re.I,
)

_MONTH_YEAR_HEADER_RE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(?:19|20)\d{2}$",
    re.I,
)


def _is_summary_label(title: str) -> bool:
    return bool(_SUMMARY_LABEL_RE.match(title.strip(" -•*:,")))


def _is_month_year_header(line: str) -> bool:
    return bool(_MONTH_YEAR_HEADER_RE.search(line.strip()))


def _extract_text_from_pdf(raw_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        print("[PDF extraction fallback] pypdf is not installed.")
        return ""

    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages_text: list[str] = []
        for page in reader.pages:
            page_text = page.extract_text() or ""
            if page_text.strip():
                pages_text.append(page_text)
        return "\n".join(pages_text)
    except Exception as err:
        print(f"[PDF extraction fallback] {type(err).__name__}: {err}")
        return ""


def _extract_lines_from_text(filename: str, text: str) -> list[dict]:
    items: list[dict] = []
    for line in _strip_html_to_text(text).splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("|") and line.endswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 2:
                amt = _parse_amount(cells[-1])
                title = " ".join(cells[:-1]).strip(" -•*,")
                if (
                    title
                    and amt > 0
                    and not set(title) <= {"-", ":", "|", " "}
                    and not _is_summary_label(title)
                ):
                    cat = _categorize_text(title)
                    items.append({
                        "title": title,
                        "category": cat,
                        "amount": round(amt, 2),
                        "recurring": _is_recurring(title),
                    })
                    continue

        match = re.search(
            r"(.+?)[\s,:\-–]+(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d{1,2})?)$",
            line,
            re.I,
        )
        if match and not _is_month_year_header(line):
            title = match.group(1).strip(" -•*,")
            amount = _parse_amount(match.group(2))
            if title and amount > 0 and not _is_summary_label(title):
                cat = _categorize_text(title)
                items.append({
                    "title": title,
                    "category": cat,
                    "amount": round(amount, 2),
                    "recurring": _is_recurring(title),
                })

    if not items:
        base_title = (
            filename.rsplit(".", 1)[0]
            .replace("_", " ")
            .replace("-", " ")
            .strip()
            or "Uploaded Bill"
        )
        items.append({
            "title": base_title.title(),
            "category": _categorize_text(base_title),
            "amount": 0.0,
            "recurring": _is_recurring(base_title),
        })
    return items


def _extract_lines_from_bytes(filename: str, raw_bytes: bytes) -> list[dict]:
    ext = filename.rsplit(".", 1)[1].lower() if "." in filename else ""
    items: list[dict] = []

    if ext == "csv":
        text = raw_bytes.decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            norm = {
                k.strip().lower(): (v or "").strip()
                for k, v in row.items()
                if k is not None
            }
            title = (
                norm.get("title")
                or norm.get("item")
                or norm.get("description")
                or norm.get("merchant")
                or norm.get("name")
                or norm.get("label")
            )
            amt_raw = (
                norm.get("amount")
                or norm.get("price")
                or norm.get("total")
                or norm.get("cost")
                or norm.get("value")
                or norm.get("inr")
                or norm.get("rs")
                or ""
            )
            amount = _parse_amount(amt_raw)
            if title and amount > 0:
                cat = norm.get("category") or _categorize_text(title)
                items.append({
                    "title": title,
                    "category": cat,
                    "amount": round(amount, 2),
                    "recurring": _is_recurring(f"{title} {cat}"),
                })
        if items:
            return items

    if ext == "pdf":
        text = _extract_text_from_pdf(raw_bytes)
        return _extract_lines_from_text(filename, text)

    text = raw_bytes.decode("utf-8-sig", errors="ignore")
    return _extract_lines_from_text(filename, text)


def _normalize_raw_items(raw_items: list) -> list[dict]:
    parsed: list[dict] = []
    for entry in raw_items or []:
        if not isinstance(entry, dict):
            continue
        title = str(
            entry.get("title")
            or entry.get("item")
            or entry.get("description")
            or ""
        ).strip()
        amount = _parse_amount(entry.get("amount") or entry.get("price") or 0.0)
        if title and amount > 0:
            cat = str(entry.get("category") or _categorize_text(title)).strip()
            parsed.append({
                "title": title,
                "category": cat,
                "amount": round(amount, 2),
                "recurring": bool(entry.get("recurring", _is_recurring(f"{title} {cat}"))),
            })
    return parsed


def _extract_job_id(obj) -> str | None:
    if isinstance(obj, dict):
        return obj.get("job_id") or obj.get("id")
    return getattr(obj, "job_id", None) or getattr(obj, "id", None)


def _extract_status(obj) -> str:
    raw = obj.get("status") if isinstance(obj, dict) else getattr(obj, "status", "")
    return str(raw or "").strip().lower()


def _extract_text_from_results(results) -> str:
    if isinstance(results, bytes):
        if results[:2] == b"PK":
            parts: list[str] = []
            with zipfile.ZipFile(io.BytesIO(results)) as zf:
                for name in zf.namelist():
                    if name.lower().endswith((".md", ".txt", ".html")):
                        parts.append(zf.read(name).decode("utf-8", errors="ignore"))
            return "\n".join(parts)
        return results.decode("utf-8", errors="ignore")

    if isinstance(results, dict):
        for key in ("markdown", "md", "text", "html", "content"):
            if results.get(key):
                return str(results[key])
        return ""

    for attr in ("markdown", "md", "text", "html", "content", "output"):
        val = getattr(results, attr, None)
        if isinstance(val, str) and val.strip():
            return val

    # Handle Sarvam DocAiGetResultsResponse_Digitise (.documents -> .pages -> .blocks -> .text)
    documents = getattr(results, "documents", None)
    if documents:
        lines: list[str] = []
        for doc in documents:
            pages = getattr(doc, "pages", None) or []
            for page in pages:
                blocks = getattr(page, "blocks", None) or []
                for block in blocks:
                    btxt = getattr(block, "text", None)
                    if isinstance(btxt, str) and btxt.strip():
                        lines.append(btxt.strip())
        if lines:
            return "\n".join(lines)
    return ""


def _call_sarvam_vision_sdk(filename: str, mime_type: str, raw_bytes: bytes) -> tuple[list[dict] | None, str | None]:
    """Run Sarvam Vision via doc_ai.parse (primary) with document_intelligence fallback."""
    enabled = os.getenv("SARVAM_VISION_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    ext = filename.rsplit(".", 1)[1].lower() if "." in filename else ""
    if not enabled or not api_key or ext not in VISION_EXTENSIONS:
        return None, None

    try:
        from sarvamai import SarvamAI  # type: ignore
    except ImportError:
        return None, None

    timeout_sec = float(os.getenv("SARVAM_VISION_TIMEOUT_SEC", "35"))
    deadline = time.monotonic() + timeout_sec

    try:
        client = SarvamAI(api_subscription_key=api_key)

        # Path 1: client.doc_ai.parse -> poll get_status -> get_results
        doc_ai = getattr(client, "doc_ai", None)
        if doc_ai is not None:
            parse_kwargs = {
                "file": [(filename, io.BytesIO(raw_bytes), mime_type or "application/octet-stream")],
                "language": SARVAM_VISION_LANGUAGE,
                "output_format": "md",
            }
            if SARVAM_VISION_MODEL and SARVAM_VISION_MODEL.lower() != "sarvam-vision":
                parse_kwargs["model"] = SARVAM_VISION_MODEL
            start_resp = doc_ai.parse(**parse_kwargs)
            job_id = _extract_job_id(start_resp)
            if job_id:
                while time.monotonic() < deadline:
                    status_resp = doc_ai.get_status(job_id)
                    status = _extract_status(status_resp)
                    if status in {"completed", "partially_completed", "succeeded", "done"}:
                        results = doc_ai.get_results(job_id)
                        extracted_text = _extract_text_from_results(results)
                        items = [i for i in _extract_lines_from_text(filename, extracted_text) if i["amount"] > 0]
                        if items:
                            return items, "sarvam_vision"
                        break
                    if status in {"failed", "error", "cancelled", "rejected"}:
                        break
                    time.sleep(1.5)

        # Path 2: client.document_intelligence job upload + start + poll + download
        doc_int = getattr(client, "document_intelligence", None)
        if doc_int is not None:
            job = doc_int.create_job(language=SARVAM_VISION_LANGUAGE, output_format="md")
            job_id = _extract_job_id(job)
            if job_id:
                upload_info = doc_int.get_upload_links(job_id=job_id, files=[filename])
                upload_url = None
                if isinstance(upload_info, dict):
                    urls = upload_info.get("upload_urls") or upload_info.get("files") or []
                    if urls and isinstance(urls[0], dict):
                        upload_url = urls[0].get("url") or urls[0].get("upload_url")
                else:
                    links = getattr(upload_info, "upload_urls", None) or getattr(upload_info, "files", None) or []
                    if links:
                        first = links[0]
                        upload_url = first.get("url") if isinstance(first, dict) else getattr(first, "url", None)

                if upload_url:
                    put_resp = requests.put(
                        upload_url,
                        data=raw_bytes,
                        headers={"Content-Type": mime_type or "application/octet-stream"},
                        timeout=25,
                    )
                    put_resp.raise_for_status()

                doc_int.start(job_id)
                while time.monotonic() < deadline:
                    status_resp = doc_int.get_status(job_id)
                    status = _extract_status(status_resp)
                    if status in {"completed", "succeeded", "done"}:
                        dl_info = doc_int.get_download_links(job_id)
                        dl_urls = []
                        if isinstance(dl_info, dict):
                            raw_urls = dl_info.get("download_urls") or dl_info.get("files") or []
                            for u in raw_urls:
                                dl_urls.append(u.get("url") if isinstance(u, dict) else u)
                        else:
                            raw_urls = getattr(dl_info, "download_urls", None) or getattr(dl_info, "files", None) or []
                            for u in raw_urls:
                                dl_urls.append(u.get("url") if isinstance(u, dict) else getattr(u, "url", u))

                        chunks: list[str] = []
                        for url in dl_urls:
                            if isinstance(url, str) and url.startswith("http"):
                                r = requests.get(url, timeout=20)
                                r.raise_for_status()
                                chunks.append(_extract_text_from_results(r.content))
                        extracted_text = "\n".join(chunks)
                        items = [i for i in _extract_lines_from_text(filename, extracted_text) if i["amount"] > 0]
                        if items:
                            return items, "sarvam_vision"
                        break
                    if status in {"failed", "error", "cancelled"}:
                        break
                    time.sleep(1.5)

        return None, None
    except Exception as err:
        print(f"[Sarvam Vision fallback] {type(err).__name__}: {err}")
        return None, None


def _call_sarvam_document_ai(filename: str, mime_type: str, raw_bytes: bytes) -> list[dict] | None:
    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    doc_url = os.getenv("SARVAM_DOC_AI_URL", "").strip()
    if not api_key or not doc_url:
        return None

    try:
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        resp = requests.post(
            doc_url,
            headers={
                "api-subscription-key": api_key,
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": SARVAM_VISION_MODEL,
                "filename": filename,
                "mime_type": mime_type or "application/octet-stream",
                "document_base64": encoded,
            },
            timeout=20,
        )
        resp.raise_for_status()
        payload = resp.json()
        parsed = _normalize_raw_items(payload.get("items") or payload.get("transactions") or [])
        return parsed or None
    except Exception as err:
        print(f"[DocAI fallback] {type(err).__name__}: {err}")
        return None


def analyze_document(filename: str, mime_type: str, raw_bytes: bytes) -> dict:
    vision_items, vision_source = _call_sarvam_vision_sdk(filename, mime_type, raw_bytes)
    if vision_items is not None and vision_source:
        items = vision_items
        source = vision_source
    else:
        ai_items = _call_sarvam_document_ai(filename, mime_type, raw_bytes)
        if ai_items is not None:
            items = ai_items
            source = "sarvam_document_ai"
        else:
            items = _extract_lines_from_bytes(filename, raw_bytes)
            source = "local_document_parser"

    category_totals: dict[str, float] = defaultdict(float)
    recurring_items: list[dict] = []
    total_spend = 0.0

    for item in items:
        amt = float(item["amount"])
        category_totals[item["category"]] += amt
        total_spend += amt
        if item["recurring"]:
            recurring_items.append(item)

    leakage_categories = {"Eating out", "Unplanned shopping"}
    leakage_total = round(
        sum(v for k, v in category_totals.items() if k in leakage_categories), 2
    )

    highlights: list[str] = []
    if leakage_total > 0:
        highlights.append(
            f"Eating out and unplanned shopping account for ₹{leakage_total:,.0f}."
        )
    if recurring_items:
        rec_total = sum(x["amount"] for x in recurring_items)
        highlights.append(
            f"Detected {len(recurring_items)} recurring/bill item(s) totaling ₹{rec_total:,.0f}."
        )
    if category_totals:
        top_cat, top_amt = max(category_totals.items(), key=lambda x: x[1])
        highlights.append(f"Highest category: {top_cat} (₹{top_amt:,.0f}).")

    return {
        "filename": filename,
        "source": source,
        "items": items,
        "category_breakdown": [
            {"category": k, "amount": round(v, 2)}
            for k, v in sorted(category_totals.items(), key=lambda x: x[1], reverse=True)
        ],
        "recurring_items": recurring_items,
        "leakage_total": leakage_total,
        "total_spend": round(total_spend, 2),
        "highlights": highlights,
    }