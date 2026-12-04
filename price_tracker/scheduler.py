from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from price_tracker.db import Database
from price_tracker.notifier import NotificationService
from price_tracker.scraper import ScrapedProduct, ScrapeError, scrape_product


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _cooldown_elapsed(last_notified_at: str | None, cooldown_minutes: int, now: datetime) -> bool:
    last_dt = _parse_iso(last_notified_at)
    if last_dt is None:
        return True
    return (now - last_dt) >= timedelta(minutes=cooldown_minutes)


def evaluate_alert_trigger(
    product: dict[str, Any],
    *,
    old_price: float | None,
    new_price: float,
    cooldown_minutes: int,
    now: datetime | None = None,
) -> str | None:
    """Return 'goal_reached', 'price_drop', or None based on product rules and cooldown."""
    current_time = now or datetime.now(timezone.utc)
    target_price = product.get("target_price")
    notify_on_target = bool(product.get("notify_on_target", 1))
    notify_on_drop = bool(product.get("notify_on_any_drop", 1))
    cooled_down = _cooldown_elapsed(product.get("last_notified_at"), cooldown_minutes, current_time)

    if notify_on_target and target_price is not None and new_price <= float(target_price):
        crossed_target = old_price is None or old_price > float(target_price)
        further_drop = old_price is not None and new_price < old_price and cooled_down
        if crossed_target or further_drop:
            return "goal_reached"

    if notify_on_drop and old_price is not None and new_price < old_price and cooled_down:
        return "price_drop"

    return None


def check_product_now(
    db: Database,
    notifier: NotificationService,
    product_id: int,
    scraper_fn: Callable[[str, str], ScrapedProduct] = scrape_product,
) -> dict[str, Any]:
    product = db.get_product(product_id)
    if product is None:
        raise ValueError(f"Product {product_id} not found")

    old_price = product.get("current_price")
    try:
        scraped = scraper_fn(product["url"], product.get("custom_selector") or "")
    except ScrapeError as exc:
        db.record_check_error(product_id, str(exc))
        updated = db.get_product(product_id)
        return {"ok": False, "error": str(exc), "product": updated, "notification": None}
    except Exception as exc:
        msg = f"Unexpected error during price check: {exc}"
        db.record_check_error(product_id, msg)
        updated = db.get_product(product_id)
        return {"ok": False, "error": msg, "product": updated, "notification": None}

    updated = db.record_check_success(
        product_id,
        price=scraped.price,
        currency=scraped.currency,
        availability=scraped.availability,
        name=scraped.name,
        image_url=scraped.image_url,
    )

    settings = db.get_settings()
    cooldown_minutes = int(settings.get("cooldown_minutes") or 180)
    trigger = evaluate_alert_trigger(
        updated,
        old_price=old_price,
        new_price=scraped.price,
        cooldown_minutes=cooldown_minutes,
    )

    notification = None
    if trigger:
        notification = notifier.notify_price_alert(
            product=updated,
            trigger_type=trigger,
            old_price=old_price,
            new_price=scraped.price,
        )
        updated = db.get_product(product_id)

    return {"ok": True, "error": "", "product": updated, "notification": notification}


class TrackerScheduler:
    """Background polling loop that checks due products at their configured intervals."""

    def __init__(
        self,
        db: Database,
        notifier: NotificationService,
        *,
        poll_seconds: int = 30,
        scraper_fn: Callable[[str, str], ScrapedProduct] = scrape_product,
    ) -> None:
        self.db = db
        self.notifier = notifier
        self.poll_seconds = poll_seconds
        self.scraper_fn = scraper_fn
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="PriceTrackerScheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    def run_due_checks(self) -> list[dict[str, Any]]:
        if not self._lock.acquire(blocking=False):
            return []
        results: list[dict[str, Any]] = []
        try:
            now = datetime.now(timezone.utc)
            for product in self.db.list_products():
                if self._stop_event.is_set():
                    break
                if not product.get("is_active"):
                    continue
                interval = max(5, int(product.get("check_interval_minutes") or 60))
                last_checked = _parse_iso(product.get("last_checked_at"))
                if last_checked is None or (now - last_checked) >= timedelta(minutes=interval):
                    res = check_product_now(self.db, self.notifier, product["id"], self.scraper_fn)
                    results.append(res)
        finally:
            self._lock.release()
        return results

    def _run_loop(self) -> None:
        # Short initial delay so Flask startup stays instant.
        if self._stop_event.wait(3):
            return
        while not self._stop_event.is_set():
            try:
                self.run_due_checks()
            except Exception:
                pass
            self._stop_event.wait(self.poll_seconds)
