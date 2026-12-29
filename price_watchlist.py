import math
import os
import sqlite3
from datetime import datetime
from urllib.parse import urlparse

import requests

WATCHLIST_CATEGORIES = [
    "Electronics",
    "Laptops & Mobiles",
    "Home Appliances",
    "Fashion",
    "Beauty & Personal Care",
    "Footwear",
    "Accessories",
    "Furniture & Home",
    "Other",
]

PLATFORM_RULES = [
    ("amazon.", "Amazon"),
    ("amzn.", "Amazon"),
    ("flipkart.", "Flipkart"),
    ("fkrt.", "Flipkart"),
    ("myntra.", "Myntra"),
    ("ajio.", "Ajio"),
    ("meesho.", "Meesho"),
    ("croma.", "Croma"),
    ("reliancedigital.", "Reliance Digital"),
    ("tatacliq.", "Tata CLiQ"),
    ("nykaa.", "Nykaa"),
    ("snapdeal.", "Snapdeal"),
    ("vijay sales", "Vijay Sales"),
    ("vijaysales.", "Vijay Sales"),
]

SIGNIFICANT_DROP_PCT = 5.0


def init_watchlist_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watchlist_items (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_name TEXT NOT NULL,
            product_url TEXT NOT NULL,
            image_url TEXT DEFAULT NULL,
            category TEXT NOT NULL DEFAULT 'Electronics',
            platform TEXT NOT NULL DEFAULT 'Other',
            original_price REAL NOT NULL,
            current_price REAL NOT NULL,
            target_price REAL NOT NULL,
            notes TEXT DEFAULT '',
            tracking_mode TEXT NOT NULL DEFAULT 'manual',
            last_price_source TEXT NOT NULL DEFAULT 'manual',
            last_checked_at TEXT DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watchlist_price_history (
            history_id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            price REAL NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            note TEXT DEFAULT '',
            recorded_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (item_id) REFERENCES watchlist_items (item_id),
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watchlist_notifications (
            notif_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            item_id INTEGER NOT NULL,
            notif_type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            previous_price REAL NOT NULL,
            current_price REAL NOT NULL,
            target_price REAL NOT NULL,
            amount_delta REAL NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            dedup_key TEXT NOT NULL UNIQUE,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (item_id) REFERENCES watchlist_items (item_id),
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watchlist_items_user ON watchlist_items(user_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watchlist_history_item ON watchlist_price_history(item_id, history_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watchlist_notif_user ON watchlist_notifications(user_id, is_read)"
    )


def validate_http_url(raw_url: str, *, required: bool = True) -> str:
    url = str(raw_url or "").strip()
    if not url:
        if required:
            raise ValueError("Product URL is required.")
        return ""
    if len(url) > 1000:
        raise ValueError("URL is too long (max 1000 characters).")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or "." not in parsed.netloc:
        raise ValueError("Please enter a valid http:// or https:// URL.")
    return url


def detect_platform(url: str) -> str:
    host = (urlparse(url).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    for token, label in PLATFORM_RULES:
        if token in host:
            return label
    return "Other"


def _parse_positive_price(value, label: str) -> float:
    try:
        num = float(str(value or "").replace(",", "").strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a valid number.") from exc
    if not math.isfinite(num) or num <= 0 or num > 100_000_000:
        raise ValueError(f"{label} must be greater than ₹0.")
    return round(num, 2)


def get_provider_status() -> dict:
    api_url = os.getenv("PRICE_PROVIDER_URL", "").strip()
    api_key = os.getenv("PRICE_PROVIDER_API_KEY", "").strip()
    provider_name = os.getenv("PRICE_PROVIDER_NAME", "Configured Price API").strip() or "Configured Price API"
    configured = bool(api_url and api_key)
    return {
        "configured": configured,
        "provider_name": provider_name if configured else "Manual Tracking",
        "mode": "provider_api" if configured else "manual",
        "note": (
            f"Automatic checks enabled via {provider_name} for supported URLs. Unsupported sites can still be updated manually."
            if configured
            else "No external price-tracking API is configured. Direct scraping of shopping sites is disabled to respect site terms—update prices manually with full history and alerts."
        ),
    }


def fetch_price_from_provider(item: dict) -> dict:
    """Pluggable provider adapter.

    Never scrapes Amazon/Flipkart/Myntra HTML directly and never fabricates prices.
    When PRICE_PROVIDER_URL and PRICE_PROVIDER_API_KEY are configured, calls the
    provider's JSON endpoint (GET ?url=<product_url>) expecting {"price": <number>}.
    """
    status = get_provider_status()
    if not status["configured"]:
        return {
            "supported": False,
            "updated": False,
            "reason": status["note"],
            "provider": "manual",
        }

    api_url = os.getenv("PRICE_PROVIDER_URL", "").strip()
    api_key = os.getenv("PRICE_PROVIDER_API_KEY", "").strip()
    api_header = os.getenv("PRICE_PROVIDER_HEADER", "X-API-Key").strip() or "X-API-Key"
    timeout_sec = float(os.getenv("PRICE_PROVIDER_TIMEOUT_SEC", "15"))

    try:
        resp = requests.get(
            api_url,
            params={"url": item["product_url"]},
            headers={api_header: api_key, "Accept": "application/json"},
            timeout=timeout_sec,
        )
        if resp.status_code in {404, 422}:
            return {
                "supported": False,
                "updated": False,
                "reason": "This product URL is not supported by the configured price provider. Update manually instead.",
                "provider": status["provider_name"],
            }
        resp.raise_for_status()
        payload = resp.json() if resp.content else {}
        raw_price = payload.get("price")
        if raw_price is None and isinstance(payload.get("data"), dict):
            raw_price = payload["data"].get("price")
        if raw_price is None:
            return {
                "supported": False,
                "updated": False,
                "reason": "Provider returned no price for this product. Please update manually.",
                "provider": status["provider_name"],
            }
        price = _parse_positive_price(raw_price, "Provider price")
        image_url = None
        raw_img = payload.get("image_url") or (
            payload.get("data", {}).get("image_url") if isinstance(payload.get("data"), dict) else None
        )
        if raw_img:
            try:
                image_url = validate_http_url(str(raw_img), required=False) or None
            except ValueError:
                image_url = None
        return {
            "supported": True,
            "updated": True,
            "price": price,
            "image_url": image_url,
            "provider": status["provider_name"],
            "source": "provider_api",
        }
    except Exception as err:
        return {
            "supported": True,
            "updated": False,
            "reason": f"Price provider request failed ({type(err).__name__}). No fabricated price was saved; please retry or update manually.",
            "provider": status["provider_name"],
        }


def _enrich_item(row) -> dict:
    d = dict(row)
    orig = round(float(d.get("original_price") or 0.0), 2)
    curr = round(float(d.get("current_price") or 0.0), 2)
    target = round(float(d.get("target_price") or 0.0), 2)

    change_from_orig = round(curr - orig, 2)
    drop_from_orig = round(max(0.0, orig - curr), 2)
    pct_change = round((change_from_orig / orig) * 100, 1) if orig > 0 else 0.0
    gap_to_target = round(max(0.0, curr - target), 2)
    target_reached = curr <= target

    if target_reached:
        status = "target_reached"
    elif curr < orig:
        status = "price_dropped"
    elif curr > orig:
        status = "price_increased"
    else:
        status = "waiting"

    d.update(
        {
            "original_price": orig,
            "current_price": curr,
            "target_price": target,
            "price_change": change_from_orig,
            "price_drop_amount": drop_from_orig,
            "price_change_pct": pct_change,
            "gap_to_target": gap_to_target,
            "potential_savings_vs_target": gap_to_target,
            "savings_below_original": drop_from_orig,
            "target_reached": target_reached,
            "status": status,
        }
    )
    return d


def _create_notification_if_needed(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    item_id: int,
    product_name: str,
    previous_price: float,
    new_price: float,
    target_price: float,
    original_price: float,
    source: str,
    force_target_check: bool = False,
) -> dict | None:
    prev_r = round(float(previous_price), 2)
    new_r = round(float(new_price), 2)
    tgt_r = round(float(target_price), 2)
    orig_r = round(float(original_price), 2)

    price_changed = abs(new_r - prev_r) >= 0.01
    if not price_changed and not force_target_check:
        return None

    notif_type = None
    title = ""
    message = ""
    amount_delta = round(prev_r - new_r, 2)

    if new_r <= tgt_r:
        # Check if the latest notification for this item already announced target_reached
        # at the exact same current & target price (prevents repeated duplicate alerts).
        latest_tgt = conn.execute(
            """
            SELECT current_price, target_price
            FROM watchlist_notifications
            WHERE user_id = ? AND item_id = ? AND notif_type = 'target_reached'
            ORDER BY notif_id DESC
            LIMIT 1
            """,
            (user_id, item_id),
        ).fetchone()
        if (
            latest_tgt
            and round(float(latest_tgt["current_price"]), 2) == new_r
            and round(float(latest_tgt["target_price"]), 2) == tgt_r
        ):
            return None

        saved_vs_ref = round(max(0.0, (prev_r if prev_r > new_r else orig_r) - new_r), 2)
        notif_type = "target_reached"
        amount_delta = saved_vs_ref
        src_label = "verified provider update" if source == "provider_api" else "manual price update"
        title = f"Target price reached: {product_name}"
        message = (
            f"{product_name} is now ₹{new_r:,.0f} (target ₹{tgt_r:,.0f}, previous ₹{prev_r:,.0f}). "
            f"Saved ₹{saved_vs_ref:,.0f} via {src_label}. Check Before You Buy before purchasing!"
        )
    elif price_changed and new_r < prev_r:
        drop_pct = ((prev_r - new_r) / prev_r) * 100.0 if prev_r > 0 else 0.0
        if drop_pct < SIGNIFICANT_DROP_PCT:
            return None
        notif_type = "price_drop"
        amount_delta = round(prev_r - new_r, 2)
        title = f"Price dropped {drop_pct:.1f}%: {product_name}"
        message = (
            f"{product_name} dropped from ₹{prev_r:,.0f} to ₹{new_r:,.0f} "
            f"(₹{amount_delta:,.0f} lower, ₹{new_r - tgt_r:,.0f} above your ₹{tgt_r:,.0f} target)."
        )
    elif price_changed and new_r > prev_r:
        inc_amt = round(new_r - prev_r, 2)
        inc_pct = (inc_amt / prev_r) * 100.0 if prev_r > 0 else 0.0
        notif_type = "price_increase"
        amount_delta = -inc_amt
        title = f"Price increased {inc_pct:.1f}%: {product_name}"
        message = (
            f"{product_name} increased from ₹{prev_r:,.0f} to ₹{new_r:,.0f} "
            f"(+₹{inc_amt:,.0f}). Consider waiting for a dip toward ₹{tgt_r:,.0f}."
        )
    else:
        return None

    dedup_key = f"{user_id}:{item_id}:{notif_type}:{prev_r:.2f}:{new_r:.2f}:{tgt_r:.2f}"
    try:
        cur = conn.execute(
            """
            INSERT INTO watchlist_notifications (
                user_id, item_id, notif_type, title, message,
                previous_price, current_price, target_price, amount_delta,
                source, dedup_key, is_read
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                user_id,
                item_id,
                notif_type,
                title,
                message,
                prev_r,
                new_r,
                tgt_r,
                amount_delta,
                source,
                dedup_key,
            ),
        )
    except sqlite3.IntegrityError:
        return None

    row = conn.execute(
        "SELECT * FROM watchlist_notifications WHERE notif_id = ?",
        (cur.lastrowid,),
    ).fetchone()
    return dict(row) if row else None


def compute_watchlist_summary(items: list[dict], unread_count: int) -> dict:
    total_watched = len(items)
    at_target_count = sum(1 for it in items if it["target_reached"])
    total_watched_value = round(sum(it["current_price"] for it in items), 2)
    total_potential_savings = round(
        sum(max(0.0, it["current_price"] - it["target_price"]) for it in items), 2
    )
    total_savings_realized_vs_original = round(
        sum(max(0.0, it["original_price"] - it["current_price"]) for it in items), 2
    )

    biggest_drop_amount = 0.0
    biggest_drop_name = ""
    for it in items:
        drop = max(0.0, it["original_price"] - it["current_price"])
        if drop > biggest_drop_amount:
            biggest_drop_amount = round(drop, 2)
            biggest_drop_name = it["product_name"]

    return {
        "total_watched": total_watched,
        "at_target_count": at_target_count,
        "total_watched_value": total_watched_value,
        "total_potential_savings": total_potential_savings,
        "total_savings_realized_vs_original": total_savings_realized_vs_original,
        "biggest_drop_amount": biggest_drop_amount,
        "biggest_drop_name": biggest_drop_name,
        "unread_notifications": int(unread_count),
    }


def list_watchlist_data(conn: sqlite3.Connection, user_id: int) -> dict:
    rows = conn.execute(
        """
        SELECT * FROM watchlist_items
        WHERE user_id = ?
        ORDER BY updated_at DESC, item_id DESC
        """,
        (user_id,),
    ).fetchall()
    items = [_enrich_item(r) for r in rows]

    notif_rows = conn.execute(
        """
        SELECT n.*, w.product_name, w.product_url, w.platform
        FROM watchlist_notifications n
        JOIN watchlist_items w ON w.item_id = n.item_id AND w.user_id = n.user_id
        WHERE n.user_id = ?
        ORDER BY n.notif_id DESC
        LIMIT 30
        """,
        (user_id,),
    ).fetchall()
    notifications = [dict(r) for r in notif_rows]
    unread_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM watchlist_notifications WHERE user_id = ? AND is_read = 0",
            (user_id,),
        ).fetchone()[0]
    )

    return {
        "items": items,
        "summary": compute_watchlist_summary(items, unread_count),
        "notifications": notifications,
        "categories": WATCHLIST_CATEGORIES,
        "provider": get_provider_status(),
    }


def get_watchlist_item(conn: sqlite3.Connection, user_id: int, item_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM watchlist_items WHERE item_id = ? AND user_id = ?",
        (item_id, user_id),
    ).fetchone()
    return _enrich_item(row) if row else None


def get_item_history(conn: sqlite3.Connection, user_id: int, item_id: int) -> dict | None:
    item = get_watchlist_item(conn, user_id, item_id)
    if not item:
        return None
    rows = conn.execute(
        """
        SELECT history_id, price, source, note, recorded_at
        FROM watchlist_price_history
        WHERE item_id = ? AND user_id = ?
        ORDER BY history_id ASC
        """,
        (item_id, user_id),
    ).fetchall()
    return {"item": item, "history": [dict(r) for r in rows]}


def add_watchlist_item(conn: sqlite3.Connection, user_id: int, payload: dict) -> dict:
    product_name = str(payload.get("product_name") or "").strip()[:140]
    if not product_name:
        raise ValueError("Product name is required.")

    product_url = validate_http_url(payload.get("product_url") or "", required=True)
    image_url = validate_http_url(payload.get("image_url") or "", required=False) or None

    category = str(payload.get("category") or "Electronics").strip()
    if category not in WATCHLIST_CATEGORIES:
        category = "Other"

    current_price = _parse_positive_price(payload.get("current_price"), "Current price")
    target_price = _parse_positive_price(payload.get("target_price"), "Target price")
    notes = str(payload.get("notes") or "").strip()[:500]
    platform = detect_platform(product_url)
    provider = get_provider_status()
    tracking_mode = "provider_api" if provider["configured"] else "manual"
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

    cur = conn.execute(
        """
        INSERT INTO watchlist_items (
            user_id, product_name, product_url, image_url, category, platform,
            original_price, current_price, target_price, notes,
            tracking_mode, last_price_source, last_checked_at, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?)
        """,
        (
            user_id,
            product_name,
            product_url,
            image_url,
            category,
            platform,
            current_price,
            current_price,
            target_price,
            notes,
            tracking_mode,
            now_str,
            now_str,
            now_str,
        ),
    )
    item_id = cur.lastrowid

    conn.execute(
        """
        INSERT INTO watchlist_price_history (item_id, user_id, price, source, note, recorded_at)
        VALUES (?, ?, ?, 'manual', 'Initial price recorded', ?)
        """,
        (item_id, user_id, current_price, now_str),
    )

    notification = None
    if current_price <= target_price:
        notification = _create_notification_if_needed(
            conn,
            user_id=user_id,
            item_id=item_id,
            product_name=product_name,
            previous_price=current_price,
            new_price=current_price,
            target_price=target_price,
            original_price=current_price,
            source="manual",
            force_target_check=True,
        )

    conn.commit()
    return {
        "item": get_watchlist_item(conn, user_id, item_id),
        "notification": notification,
    }


def update_watchlist_item(
    conn: sqlite3.Connection, user_id: int, item_id: int, payload: dict
) -> dict | None:
    existing = get_watchlist_item(conn, user_id, item_id)
    if not existing:
        return None

    product_name = (
        str(payload.get("product_name")).strip()[:140]
        if payload.get("product_name") is not None
        else existing["product_name"]
    )
    if not product_name:
        raise ValueError("Product name cannot be empty.")

    product_url = (
        validate_http_url(payload.get("product_url"), required=True)
        if payload.get("product_url") is not None
        else existing["product_url"]
    )
    image_url = (
        (validate_http_url(payload.get("image_url"), required=False) or None)
        if "image_url" in payload
        else existing["image_url"]
    )
    category = str(payload.get("category") or existing["category"]).strip()
    if category not in WATCHLIST_CATEGORIES:
        category = existing["category"]

    target_price = (
        _parse_positive_price(payload.get("target_price"), "Target price")
        if payload.get("target_price") not in (None, "")
        else existing["target_price"]
    )
    notes = (
        str(payload.get("notes") or "").strip()[:500]
        if "notes" in payload
        else (existing["notes"] or "")
    )
    platform = detect_platform(product_url)
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

    conn.execute(
        """
        UPDATE watchlist_items
        SET product_name = ?,
            product_url = ?,
            image_url = ?,
            category = ?,
            platform = ?,
            target_price = ?,
            notes = ?,
            updated_at = ?
        WHERE item_id = ? AND user_id = ?
        """,
        (
            product_name,
            product_url,
            image_url,
            category,
            platform,
            target_price,
            notes,
            now_str,
            item_id,
            user_id,
        ),
    )

    notification = _create_notification_if_needed(
        conn,
        user_id=user_id,
        item_id=item_id,
        product_name=product_name,
        previous_price=existing["current_price"],
        new_price=existing["current_price"],
        target_price=target_price,
        original_price=existing["original_price"],
        source=existing["last_price_source"],
        force_target_check=True,
    )
    conn.commit()
    return {
        "item": get_watchlist_item(conn, user_id, item_id),
        "notification": notification,
    }


def record_price_update(
    conn: sqlite3.Connection,
    user_id: int,
    item_id: int,
    new_price_raw,
    *,
    source: str = "manual",
    note: str = "",
    image_url: str | None = None,
) -> dict | None:
    existing = get_watchlist_item(conn, user_id, item_id)
    if not existing:
        return None

    new_price = _parse_positive_price(new_price_raw, "Updated price")
    if source not in {"manual", "provider_api"}:
        source = "manual"
    clean_note = str(note or "").strip()[:240]
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    prev_price = existing["current_price"]
    price_changed = abs(new_price - prev_price) >= 0.01

    if image_url:
        conn.execute(
            """
            UPDATE watchlist_items
            SET current_price = ?,
                image_url = COALESCE(image_url, ?),
                last_price_source = ?,
                last_checked_at = ?,
                updated_at = ?
            WHERE item_id = ? AND user_id = ?
            """,
            (new_price, image_url, source, now_str, now_str, item_id, user_id),
        )
    else:
        conn.execute(
            """
            UPDATE watchlist_items
            SET current_price = ?,
                last_price_source = ?,
                last_checked_at = ?,
                updated_at = ?
            WHERE item_id = ? AND user_id = ?
            """,
            (new_price, source, now_str, now_str, item_id, user_id),
        )

    history_recorded = False
    if price_changed:
        default_note = (
            "Verified price check via API" if source == "provider_api" else "Manual price update"
        )
        conn.execute(
            """
            INSERT INTO watchlist_price_history (item_id, user_id, price, source, note, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (item_id, user_id, new_price, source, clean_note or default_note, now_str),
        )
        history_recorded = True

    notification = _create_notification_if_needed(
        conn,
        user_id=user_id,
        item_id=item_id,
        product_name=existing["product_name"],
        previous_price=prev_price,
        new_price=new_price,
        target_price=existing["target_price"],
        original_price=existing["original_price"],
        source=source,
        force_target_check=False,
    )

    conn.commit()
    return {
        "item": get_watchlist_item(conn, user_id, item_id),
        "price_changed": price_changed,
        "history_recorded": history_recorded,
        "notification": notification,
    }


def delete_watchlist_item(conn: sqlite3.Connection, user_id: int, item_id: int) -> bool:
    existing = conn.execute(
        "SELECT item_id FROM watchlist_items WHERE item_id = ? AND user_id = ?",
        (item_id, user_id),
    ).fetchone()
    if not existing:
        return False
    conn.execute(
        "DELETE FROM watchlist_notifications WHERE item_id = ? AND user_id = ?",
        (item_id, user_id),
    )
    conn.execute(
        "DELETE FROM watchlist_price_history WHERE item_id = ? AND user_id = ?",
        (item_id, user_id),
    )
    conn.execute(
        "DELETE FROM watchlist_items WHERE item_id = ? AND user_id = ?",
        (item_id, user_id),
    )
    conn.commit()
    return True


def mark_notifications_read(
    conn: sqlite3.Connection, user_id: int, notif_id: int | None = None
) -> int:
    if notif_id is not None:
        cur = conn.execute(
            "UPDATE watchlist_notifications SET is_read = 1 WHERE user_id = ? AND notif_id = ?",
            (user_id, int(notif_id)),
        )
    else:
        cur = conn.execute(
            "UPDATE watchlist_notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0",
            (user_id,),
        )
    conn.commit()
    return cur.rowcount
