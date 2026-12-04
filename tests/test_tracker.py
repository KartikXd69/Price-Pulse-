from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from price_tracker.app import PASSWORD_MASK, create_app
from price_tracker.db import Database
from price_tracker.notifier import NotificationService
from price_tracker.scheduler import evaluate_alert_trigger
from price_tracker.scraper import ScrapedProduct, ScrapeError, detect_site, extract_product_data, parse_price


class ScraperTests(unittest.TestCase):
    def test_detect_site_and_parse_price(self) -> None:
        self.assertEqual(detect_site("https://www.amazon.in/dp/B09G9BL5CP"), "amazon")
        self.assertEqual(detect_site("https://www.flipkart.com/apple-iphone/p/itm123"), "flipkart")
        self.assertEqual(detect_site("https://www.bookswagon.com/book/clean-code/9780132350884"), "bookswagon")
        self.assertEqual(detect_site("https://example-store.com/item/1"), "generic")

        self.assertEqual(parse_price("₹1,29,999.00"), (129999.0, "INR"))
        self.assertEqual(parse_price("Rs. 499"), (499.0, "INR"))
        self.assertEqual(parse_price("$29.99"), (29.99, "USD"))
        self.assertEqual(parse_price("€19.50"), (19.5, "EUR"))

    def test_extract_amazon_html(self) -> None:
        html = """
        <html>
          <body>
            <span id="productTitle">Sony WH-1000XM5 Wireless Headphones</span>
            <div id="corePriceDisplay_desktop_feature_div">
              <span class="a-price"><span class="a-offscreen">₹24,990.00</span></span>
            </div>
            <img id="landingImage" src="https://m.media-amazon.com/images/I/sample.jpg" />
            <div id="availability"><span>In stock</span></div>
          </body>
        </html>
        """
        res = extract_product_data(html, "https://www.amazon.in/dp/B09XS7JWHH")
        self.assertEqual(res.site, "amazon")
        self.assertEqual(res.name, "Sony WH-1000XM5 Wireless Headphones")
        self.assertEqual(res.price, 24990.0)
        self.assertEqual(res.currency, "INR")
        self.assertEqual(res.availability, "In Stock")

    def test_amazon_captcha_raises_clear_error(self) -> None:
        html = "<html><title>Robot Check</title><form action='/errors/validateCaptcha'></form></html>"
        with self.assertRaises(ScrapeError):
            extract_product_data(html, "https://www.amazon.in/dp/B09XS7JWHH")

    def test_extract_flipkart_html(self) -> None:
        html = """
        <html>
          <head>
            <script>window.__CFG__ = { recaptchaSiteKey: "abc123" };</script>
          </head>
          <body>
            <span class="VU-ZEz">Apple AirPods Pro (2nd Generation)</span>
            <div class="Nx9bqj CxhGGd">₹18,999</div>
            <img class="DByuf4" src="https://rukminim2.flixcart.com/image/sample.jpg" />
          </body>
        </html>
        """
        res = extract_product_data(html, "https://www.flipkart.com/airpods-pro/p/itm1")
        self.assertEqual(res.site, "flipkart")
        self.assertEqual(res.name, "Apple AirPods Pro (2nd Generation)")
        self.assertEqual(res.price, 18999.0)
        self.assertEqual(res.currency, "INR")

    def test_flipkart_bot_block_raises_clear_error(self) -> None:
        html = "<html><title>Are you a human?</title><body><p>Are you a human? Verify to continue.</p></body></html>"
        with self.assertRaises(ScrapeError):
            extract_product_data(html, "https://www.flipkart.com/airpods-pro/p/itm1")

    def test_extract_bookswagon_html(self) -> None:
        html = """
        <html>
          <body>
            <span id="ctl00_phBody_ProductDetail_lblTitle">Designing Data-Intensive Applications</span>
            <label id="ctl00_phBody_ProductDetail_lblourPrice">Rs. 1,450</label>
            <img id="ctl00_phBody_ProductDetail_imgProduct" src="/images/book.jpg" />
            <span id="ctl00_phBody_ProductDetail_lblAvailable">Available</span>
          </body>
        </html>
        """
        res = extract_product_data(html, "https://www.bookswagon.com/book/ddia/9781449373320")
        self.assertEqual(res.site, "bookswagon")
        self.assertEqual(res.name, "Designing Data-Intensive Applications")
        self.assertEqual(res.price, 1450.0)
        self.assertEqual(res.image_url, "https://www.bookswagon.com/images/book.jpg")

    def test_extract_generic_json_ld_and_custom_selector(self) -> None:
        html = """
        <html>
          <head>
            <script type="application/ld+json">
            {
              "@context": "https://schema.org/",
              "@type": "Product",
              "name": "Mechanical Keyboard K2",
              "image": "https://shop.example.com/k2.png",
              "offers": {
                "@type": "Offer",
                "priceCurrency": "USD",
                "price": "89.50",
                "availability": "https://schema.org/InStock"
              }
            }
            </script>
          </head>
          <body>
            <h1>Mechanical Keyboard K2</h1>
            <div class="special-member-price">$79.00</div>
          </body>
        </html>
        """
        generic = extract_product_data(html, "https://shop.example.com/k2")
        self.assertEqual(generic.price, 89.50)
        self.assertEqual(generic.currency, "USD")

        custom = extract_product_data(html, "https://shop.example.com/k2", custom_selector=".special-member-price")
        self.assertEqual(custom.price, 79.00)
        self.assertEqual(custom.currency, "USD")


class AlertAndAppTests(unittest.TestCase):
    def test_alert_trigger_rules_and_cooldown(self) -> None:
        now = datetime.now(timezone.utc)
        product = {
            "target_price": 1000.0,
            "notify_on_target": 1,
            "notify_on_any_drop": 1,
            "last_notified_at": None,
        }
        # Dropped above target -> price_drop
        self.assertEqual(
            evaluate_alert_trigger(product, old_price=1200.0, new_price=1100.0, cooldown_minutes=180, now=now),
            "price_drop",
        )
        # Crossed target -> goal_reached even if recently notified
        product["last_notified_at"] = (now - timedelta(minutes=10)).isoformat()
        self.assertEqual(
            evaluate_alert_trigger(product, old_price=1100.0, new_price=950.0, cooldown_minutes=180, now=now),
            "goal_reached",
        )
        # Unchanged price -> no alert
        self.assertIsNone(
            evaluate_alert_trigger(product, old_price=950.0, new_price=950.0, cooldown_minutes=180, now=now)
        )

    def test_end_to_end_api_flow(self) -> None:
        prices_to_return = [1500.0, 1300.0, 950.0]
        call_index = {"i": 0}

        def fake_scraper(url: str, custom_selector: str = "") -> ScrapedProduct:
            idx = min(call_index["i"], len(prices_to_return) - 1)
            call_index["i"] += 1
            return ScrapedProduct(
                url=url,
                site="bookswagon",
                name="Clean Code",
                price=prices_to_return[idx],
                currency="INR",
                image_url="https://www.bookswagon.com/cover.jpg",
                availability="In Stock",
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = Path(tmpdir) / "test.db"
            app = create_app(db_path=db_file, start_scheduler=False, scraper_fn=fake_scraper)
            client = app.test_client()

            # Disable Windows toast during automated tests
            with patch.object(NotificationService, "send_windows_toast", return_value=(True, "")):
                # 1. Create product -> initial price 1500
                resp = client.post(
                    "/api/products",
                    json={
                        "url": "https://www.bookswagon.com/book/clean-code/123",
                        "target_price": 1000,
                        "check_interval_minutes": 30,
                    },
                )
                self.assertEqual(resp.status_code, 201)
                product = resp.get_json()["product"]
                pid = product["id"]
                self.assertEqual(product["current_price"], 1500.0)

                # 2. Check -> price drops to 1300 -> triggers price_drop
                resp2 = client.post(f"/api/products/{pid}/check")
                self.assertEqual(resp2.status_code, 200)
                body2 = resp2.get_json()
                self.assertTrue(body2["ok"])
                self.assertEqual(body2["product"]["current_price"], 1300.0)
                self.assertIsNotNone(body2["notification"])
                self.assertEqual(body2["notification"]["trigger_type"], "price_drop")

                # 3. Check -> price drops to 950 (<= 1000) -> triggers goal_reached
                resp3 = client.post(f"/api/products/{pid}/check")
                body3 = resp3.get_json()
                self.assertEqual(body3["product"]["lowest_price"], 950.0)
                self.assertEqual(body3["notification"]["trigger_type"], "goal_reached")

                # 4. History & Notifications endpoints
                hist = client.get(f"/api/products/{pid}/history").get_json()["history"]
                self.assertEqual([h["price"] for h in hist], [1500.0, 1300.0, 950.0])

                notifs = client.get("/api/notifications").get_json()
                self.assertEqual(notifs["unread_count"], 2)
                self.assertEqual(len(notifs["notifications"]), 2)

                # Mark all read
                client.post("/api/notifications/read-all")
                self.assertEqual(client.get("/api/notifications").get_json()["unread_count"], 0)

            # 5. Settings password masking
            client.put("/api/settings", json={"smtp_password": "secret-app-password", "email_enabled": True})
            settings = client.get("/api/settings").get_json()["settings"]
            self.assertEqual(settings["smtp_password"], PASSWORD_MASK)
            self.assertTrue(settings["has_smtp_password"])

            # Delete product
            del_resp = client.delete(f"/api/products/{pid}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(client.get("/api/products").get_json()["products"], [])


if __name__ == "__main__":
    unittest.main()
