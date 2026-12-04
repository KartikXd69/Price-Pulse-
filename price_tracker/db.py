from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_SETTINGS: dict[str, str] = {
    "toast_enabled": "true",
    "email_enabled": "false",
    "smtp_host": "smtp.gmail.com",
    "smtp_port": "587",
    "smtp_use_ssl": "false",
    "smtp_username": "",
    "smtp_password": "",
    "email_from": "",
    "email_to": "",
    "default_interval_minutes": "60",
    "cooldown_minutes": "180",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    """Thread-safe SQLite wrapper for products, price history, alerts, and settings."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    site TEXT NOT NULL DEFAULT 'generic',
                    currency TEXT NOT NULL DEFAULT 'INR',
                    current_price REAL,
                    initial_price REAL,
                    lowest_price REAL,
                    highest_price REAL,
                    target_price REAL,
                    notify_on_any_drop INTEGER NOT NULL DEFAULT 1,
                    notify_on_target INTEGER NOT NULL DEFAULT 1,
                    custom_selector TEXT DEFAULT '',
                    image_url TEXT DEFAULT '',
                    availability TEXT DEFAULT 'Unknown',
                    check_interval_minutes INTEGER NOT NULL DEFAULT 60,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    last_checked_at TEXT,
                    last_notified_at TEXT,
                    last_error TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id INTEGER NOT NULL,
                    price REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'INR',
                    availability TEXT DEFAULT 'Unknown',
                    checked_at TEXT NOT NULL,
                    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_price_history_product_time
                    ON price_history(product_id, checked_at);

                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id INTEGER,
                    trigger_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    old_price REAL,
                    new_price REAL,
                    channels_sent TEXT NOT NULL DEFAULT '[]',
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_notifications_created
                    ON notifications(created_at DESC);

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, value),
                )

    def get_settings(self) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        result = dict(DEFAULT_SETTINGS)
        for row in rows:
            result[row["key"]] = row["value"]
        return result

    def update_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        with self.connect() as conn:
            for key, value in updates.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                if isinstance(value, bool):
                    serialized = "true" if value else "false"
                else:
                    serialized = str(value if value is not None else "")
                conn.execute(
                    """
                    INSERT INTO settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, serialized),
                )
        return self.get_settings()

    def list_products(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT p.*,
                       (SELECT ph.price FROM price_history ph
                        WHERE ph.product_id = p.id
                        ORDER BY ph.id DESC LIMIT 1 OFFSET 1) AS previous_price
                FROM products p
                ORDER BY p.is_active DESC, p.created_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_product(self, product_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT p.*,
                       (SELECT ph.price FROM price_history ph
                        WHERE ph.product_id = p.id
                        ORDER BY ph.id DESC LIMIT 1 OFFSET 1) AS previous_price
                FROM products p
                WHERE p.id = ?
                """,
                (product_id,),
            ).fetchone()
        return dict(row) if row else None

    def create_product(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        current_price = data.get("current_price")
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO products (
                    name, url, site, currency, current_price, initial_price,
                    lowest_price, highest_price, target_price, notify_on_any_drop,
                    notify_on_target, custom_selector, image_url, availability,
                    check_interval_minutes, is_active, last_checked_at, last_error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["name"],
                    data["url"],
                    data.get("site", "generic"),
                    data.get("currency", "INR"),
                    current_price,
                    current_price,
                    current_price,
                    current_price,
                    data.get("target_price"),
                    1 if data.get("notify_on_any_drop", True) else 0,
                    1 if data.get("notify_on_target", True) else 0,
                    data.get("custom_selector", ""),
                    data.get("image_url", ""),
                    data.get("availability", "Unknown"),
                    int(data.get("check_interval_minutes", 60)),
                    1 if data.get("is_active", True) else 0,
                    now if current_price is not None else None,
                    data.get("last_error", ""),
                    now,
                ),
            )
            product_id = int(cursor.lastrowid)
            if current_price is not None:
                conn.execute(
                    """
                    INSERT INTO price_history (product_id, price, currency, availability, checked_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        product_id,
                        float(current_price),
                        data.get("currency", "INR"),
                        data.get("availability", "Unknown"),
                        now,
                    ),
                )
        created = self.get_product(product_id)
        assert created is not None
        return created

    def update_product(self, product_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name",
            "url",
            "site",
            "target_price",
            "notify_on_any_drop",
            "notify_on_target",
            "custom_selector",
            "check_interval_minutes",
            "is_active",
        }
        fields: list[str] = []
        values: list[Any] = []
        for key, value in updates.items():
            if key not in allowed:
                continue
            if key in {"notify_on_any_drop", "notify_on_target", "is_active"}:
                value = 1 if value else 0
            fields.append(f"{key} = ?")
            values.append(value)

        if not fields:
            return self.get_product(product_id)

        values.append(product_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE products SET {', '.join(fields)} WHERE id = ?", values)
        return self.get_product(product_id)

    def delete_product(self, product_id: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        return cursor.rowcount > 0

    def record_check_success(
        self,
        product_id: int,
        *,
        price: float,
        currency: str,
        availability: str,
        name: str | None = None,
        image_url: str | None = None,
        checked_at: str | None = None,
    ) -> dict[str, Any]:
        ts = checked_at or utc_now_iso()
        with self.connect() as conn:
            existing = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            if existing is None:
                raise ValueError(f"Product {product_id} not found")

            initial_price = existing["initial_price"] if existing["initial_price"] is not None else price
            lowest_price = min(existing["lowest_price"], price) if existing["lowest_price"] is not None else price
            highest_price = max(existing["highest_price"], price) if existing["highest_price"] is not None else price
            next_name = name if (name and existing["name"].startswith("http")) else existing["name"]
            next_image = image_url or existing["image_url"]

            conn.execute(
                """
                UPDATE products
                SET name = ?,
                    currency = ?,
                    current_price = ?,
                    initial_price = ?,
                    lowest_price = ?,
                    highest_price = ?,
                    image_url = ?,
                    availability = ?,
                    last_checked_at = ?,
                    last_error = ''
                WHERE id = ?
                """,
                (
                    next_name,
                    currency,
                    price,
                    initial_price,
                    lowest_price,
                    highest_price,
                    next_image,
                    availability,
                    ts,
                    product_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO price_history (product_id, price, currency, availability, checked_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (product_id, price, currency, availability, ts),
            )
        updated = self.get_product(product_id)
        assert updated is not None
        return updated

    def record_check_error(self, product_id: int, error_message: str) -> None:
        ts = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE products
                SET last_checked_at = ?, last_error = ?
                WHERE id = ?
                """,
                (ts, error_message[:500], product_id),
            )

    def mark_product_notified(self, product_id: int, notified_at: str | None = None) -> None:
        ts = notified_at or utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE products SET last_notified_at = ? WHERE id = ?",
                (ts, product_id),
            )

    def get_price_history(self, product_id: int, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, product_id, price, currency, availability, checked_at
                FROM price_history
                WHERE product_id = ?
                ORDER BY checked_at ASC, id ASC
                LIMIT ?
                """,
                (product_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_notification(
        self,
        *,
        product_id: int | None,
        trigger_type: str,
        title: str,
        message: str,
        old_price: float | None,
        new_price: float | None,
        channels_sent: list[str],
    ) -> dict[str, Any]:
        ts = utc_now_iso()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO notifications (
                    product_id, trigger_type, title, message,
                    old_price, new_price, channels_sent, is_read, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    product_id,
                    trigger_type,
                    title,
                    message,
                    old_price,
                    new_price,
                    json.dumps(channels_sent),
                    ts,
                ),
            )
            notif_id = int(cursor.lastrowid)
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (notif_id,)).fetchone()
        return self._serialize_notification(row)

    def list_notifications(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT n.*, p.name AS product_name, p.url AS product_url, p.site AS product_site
                FROM notifications n
                LEFT JOIN products p ON p.id = n.product_id
                ORDER BY n.created_at DESC, n.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [self._serialize_notification(row) for row in rows]

    def unread_notification_count(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM notifications WHERE is_read = 0").fetchone()
        return int(row["cnt"]) if row else 0

    def mark_notification_read(self, notification_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))

    def mark_all_notifications_read(self) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0")

    def clear_notifications(self) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM notifications")

    @staticmethod
    def _serialize_notification(row: sqlite3.Row | None) -> dict[str, Any]:
        assert row is not None
        item = dict(row)
        try:
            item["channels_sent"] = json.loads(item.get("channels_sent") or "[]")
        except json.JSONDecodeError:
            item["channels_sent"] = []
        return item
