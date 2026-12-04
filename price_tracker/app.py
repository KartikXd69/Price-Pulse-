from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Callable

from flask import Flask, jsonify, render_template, request

from price_tracker.db import Database
from price_tracker.notifier import NotificationService
from price_tracker.scheduler import TrackerScheduler, check_product_now
from price_tracker.scraper import ScrapedProduct, ScrapeError, detect_site, default_currency_for_url, scrape_product

PASSWORD_MASK = "••••••••"


def _compute_stats(products: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(products)
    active = sum(1 for p in products if p.get("is_active"))
    goals_reached = 0
    drops_from_initial = 0
    for p in products:
        cur = p.get("current_price")
        target = p.get("target_price")
        initial = p.get("initial_price")
        if cur is not None and target is not None and cur <= target:
            goals_reached += 1
        if cur is not None and initial is not None and cur < initial:
            drops_from_initial += 1
    return {
        "total_products": total,
        "active_products": active,
        "goals_reached": goals_reached,
        "price_drops": drops_from_initial,
    }


def create_app(
    *,
    db_path: str | Path | None = None,
    start_scheduler: bool = True,
    scraper_fn: Callable[[str, str], ScrapedProduct] = scrape_product,
) -> Flask:
    base_dir = Path(__file__).resolve().parent
    resolved_db = Path(db_path) if db_path else base_dir.parent / "data" / "price_tracker.db"

    app = Flask(
        __name__,
        template_folder=str(base_dir / "templates"),
        static_folder=str(base_dir / "static"),
    )

    db = Database(resolved_db)
    notifier = NotificationService(db)
    scheduler = TrackerScheduler(db, notifier, poll_seconds=30, scraper_fn=scraper_fn)

    app.extensions["db"] = db
    app.extensions["notifier"] = notifier
    app.extensions["scheduler"] = scheduler
    app.extensions["scraper_fn"] = scraper_fn

    if start_scheduler:
        scheduler.start()

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/api/products")
    def api_list_products() -> Any:
        products = db.list_products()
        return jsonify(
            {
                "products": products,
                "stats": _compute_stats(products),
                "unread_count": db.unread_notification_count(),
            }
        )

    @app.post("/api/products/preview")
    def api_preview_product() -> Any:
        payload = request.get_json(silent=True) or {}
        url = str(payload.get("url") or "").strip()
        custom_selector = str(payload.get("custom_selector") or "").strip()
        if not url:
            return jsonify({"error": "Product URL is required."}), 400
        try:
            scraped = scraper_fn(url, custom_selector)
        except ScrapeError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": f"Failed to fetch product: {exc}"}), 400
        return jsonify(
            {
                "url": scraped.url,
                "site": scraped.site,
                "name": scraped.name,
                "price": scraped.price,
                "currency": scraped.currency,
                "image_url": scraped.image_url,
                "availability": scraped.availability,
            }
        )

    @app.post("/api/products")
    def api_create_product() -> Any:
        payload = request.get_json(silent=True) or {}
        url = str(payload.get("url") or "").strip()
        if not url:
            return jsonify({"error": "Product URL is required."}), 400

        custom_selector = str(payload.get("custom_selector") or "").strip()
        name = str(payload.get("name") or "").strip()
        target_raw = payload.get("target_price")
        target_price = float(target_raw) if target_raw not in (None, "") else None
        interval = max(5, int(payload.get("check_interval_minutes") or 60))
        auto_fetch = bool(payload.get("auto_fetch", True))

        current_price_raw = payload.get("current_price")
        current_price = float(current_price_raw) if current_price_raw not in (None, "") else None
        currency = str(payload.get("currency") or default_currency_for_url(url)).upper()
        site = detect_site(url)
        image_url = str(payload.get("image_url") or "")
        availability = str(payload.get("availability") or "Unknown")
        last_error = ""

        if auto_fetch and current_price is None:
            try:
                scraped = scraper_fn(url, custom_selector)
                name = name or scraped.name
                current_price = scraped.price
                currency = scraped.currency
                site = scraped.site
                image_url = scraped.image_url
                availability = scraped.availability
            except ScrapeError as exc:
                last_error = str(exc)
            except Exception as exc:
                last_error = str(exc)

        if not name:
            name = url

        try:
            product = db.create_product(
                {
                    "name": name,
                    "url": url,
                    "site": site,
                    "currency": currency,
                    "current_price": current_price,
                    "target_price": target_price,
                    "notify_on_any_drop": bool(payload.get("notify_on_any_drop", True)),
                    "notify_on_target": bool(payload.get("notify_on_target", True)),
                    "custom_selector": custom_selector,
                    "image_url": image_url,
                    "availability": availability,
                    "check_interval_minutes": interval,
                    "is_active": True,
                    "last_error": last_error,
                }
            )
        except sqlite3.IntegrityError:
            return jsonify({"error": "This product URL is already being tracked."}), 409

        # Trigger immediate goal alert if initial fetch already meets goal price
        notification = None
        if current_price is not None and target_price is not None and current_price <= target_price and product.get("notify_on_target"):
            notification = notifier.notify_price_alert(
                product=product,
                trigger_type="goal_reached",
                old_price=None,
                new_price=current_price,
            )
            product = db.get_product(product["id"]) or product

        return jsonify({"product": product, "notification": notification}), 201

    @app.patch("/api/products/<int:product_id>")
    def api_update_product(product_id: int) -> Any:
        existing = db.get_product(product_id)
        if existing is None:
            return jsonify({"error": "Product not found."}), 404
        payload = request.get_json(silent=True) or {}
        updates: dict[str, Any] = {}
        if "name" in payload and str(payload["name"]).strip():
            updates["name"] = str(payload["name"]).strip()
        if "target_price" in payload:
            raw = payload["target_price"]
            updates["target_price"] = float(raw) if raw not in (None, "") else None
        if "check_interval_minutes" in payload:
            updates["check_interval_minutes"] = max(5, int(payload["check_interval_minutes"]))
        if "notify_on_any_drop" in payload:
            updates["notify_on_any_drop"] = bool(payload["notify_on_any_drop"])
        if "notify_on_target" in payload:
            updates["notify_on_target"] = bool(payload["notify_on_target"])
        if "custom_selector" in payload:
            updates["custom_selector"] = str(payload["custom_selector"] or "").strip()
        if "is_active" in payload:
            updates["is_active"] = bool(payload["is_active"])

        updated = db.update_product(product_id, updates)
        return jsonify({"product": updated})

    @app.delete("/api/products/<int:product_id>")
    def api_delete_product(product_id: int) -> Any:
        deleted = db.delete_product(product_id)
        if not deleted:
            return jsonify({"error": "Product not found."}), 404
        return jsonify({"ok": True})

    @app.post("/api/products/<int:product_id>/check")
    def api_check_product(product_id: int) -> Any:
        if db.get_product(product_id) is None:
            return jsonify({"error": "Product not found."}), 404
        result = check_product_now(db, notifier, product_id, scraper_fn=scraper_fn)
        status_code = 200 if result["ok"] else 200
        return jsonify(result), status_code

    @app.post("/api/products/check-all")
    def api_check_all() -> Any:
        results = []
        for product in db.list_products():
            if product.get("is_active"):
                results.append(check_product_now(db, notifier, product["id"], scraper_fn=scraper_fn))
        return jsonify({"results": results, "checked_count": len(results)})

    @app.get("/api/products/<int:product_id>/history")
    def api_product_history(product_id: int) -> Any:
        product = db.get_product(product_id)
        if product is None:
            return jsonify({"error": "Product not found."}), 404
        history = db.get_price_history(product_id, limit=300)
        return jsonify({"product": product, "history": history})

    @app.get("/api/notifications")
    def api_list_notifications() -> Any:
        return jsonify(
            {
                "notifications": db.list_notifications(limit=80),
                "unread_count": db.unread_notification_count(),
            }
        )

    @app.post("/api/notifications/<int:notification_id>/read")
    def api_read_notification(notification_id: int) -> Any:
        db.mark_notification_read(notification_id)
        return jsonify({"ok": True, "unread_count": db.unread_notification_count()})

    @app.post("/api/notifications/read-all")
    def api_read_all_notifications() -> Any:
        db.mark_all_notifications_read()
        return jsonify({"ok": True, "unread_count": 0})

    @app.delete("/api/notifications")
    def api_clear_notifications() -> Any:
        db.clear_notifications()
        return jsonify({"ok": True, "unread_count": 0})

    @app.get("/api/settings")
    def api_get_settings() -> Any:
        settings = db.get_settings()
        has_pw = bool(settings.get("smtp_password"))
        masked = dict(settings)
        masked["smtp_password"] = PASSWORD_MASK if has_pw else ""
        masked["has_smtp_password"] = has_pw
        return jsonify({"settings": masked})

    @app.put("/api/settings")
    def api_update_settings() -> Any:
        payload = request.get_json(silent=True) or {}
        updates = dict(payload)
        if updates.get("smtp_password") == PASSWORD_MASK:
            updates.pop("smtp_password", None)
        saved = db.update_settings(updates)
        has_pw = bool(saved.get("smtp_password"))
        masked = dict(saved)
        masked["smtp_password"] = PASSWORD_MASK if has_pw else ""
        masked["has_smtp_password"] = has_pw
        return jsonify({"settings": masked})

    @app.post("/api/settings/test-toast")
    def api_test_toast() -> Any:
        ok, err = notifier.send_windows_toast(
            "PricePulse Test Alert",
            "Desktop toast notifications are configured and working!",
        )
        channels = ["in_app"]
        if ok:
            channels.append("toast")
        db.add_notification(
            product_id=None,
            trigger_type="test",
            title="Test Desktop Notification",
            message="Desktop toast test triggered from Settings." if ok else f"Toast failed: {err}",
            old_price=None,
            new_price=None,
            channels_sent=channels,
        )
        return jsonify({"ok": ok, "error": err})

    @app.post("/api/settings/test-email")
    def api_test_email() -> Any:
        payload = request.get_json(silent=True) or {}
        current = db.get_settings()
        merged = dict(current)
        for key, value in payload.items():
            if key == "smtp_password" and value == PASSWORD_MASK:
                continue
            if value is not None:
                merged[key] = str(value)
        ok, err = notifier.send_email(
            merged,
            subject="PricePulse — Test Email Alert",
            plain_body="Your email alert settings are working! You will receive notifications here when tracked prices drop or hit your goal price.",
            html_body="<p><strong>PricePulse Email Test Successful!</strong></p><p>You will receive alerts here when tracked prices drop or reach your goal price.</p>",
        )
        return jsonify({"ok": ok, "error": err})

    return app
