from __future__ import annotations

import gzip
import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any

from lxml import html as lxml_html

USER_AGENTS = [
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) "
        "Gecko/20100101 Firefox/133.0"
    ),
]

CURRENCY_SYMBOLS: dict[str, str] = {
    "₹": "INR",
    "rs.": "INR",
    "rs": "INR",
    "inr": "INR",
    "$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
}

SITE_CURRENCY_DEFAULTS: dict[str, str] = {
    "amazon.in": "INR",
    "flipkart": "INR",
    "bookswagon": "INR",
    "myntra": "INR",
    "meesho": "INR",
    "nykaa": "INR",
    "croma": "INR",
    "snapdeal": "INR",
    "amazon.com": "USD",
    "amazon.co.uk": "GBP",
    "amazon.de": "EUR",
}


class ScrapeError(Exception):
    """Raised when a product page cannot be fetched or parsed reliably."""


@dataclass
class ScrapedProduct:
    url: str
    site: str
    name: str
    price: float
    currency: str
    image_url: str = ""
    availability: str = "In Stock"


def detect_site(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    if "amazon." in host or "amzn." in host:
        return "amazon"
    if "flipkart." in host:
        return "flipkart"
    if "bookswagon." in host:
        return "bookswagon"
    if "myntra." in host:
        return "myntra"
    if "meesho." in host:
        return "meesho"
    if "nykaa." in host:
        return "nykaa"
    if "croma." in host:
        return "croma"
    if "snapdeal." in host:
        return "snapdeal"
    return "generic"


def default_currency_for_url(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    for domain_key, currency in SITE_CURRENCY_DEFAULTS.items():
        if domain_key in host:
            return currency
    if host.endswith(".in"):
        return "INR"
    if host.endswith(".co.uk"):
        return "GBP"
    if host.endswith(".de") or host.endswith(".fr"):
        return "EUR"
    return "INR"


def parse_price(raw_text: str | float | int | None, default_currency: str = "INR") -> tuple[float | None, str]:
    if raw_text is None:
        return None, default_currency
    if isinstance(raw_text, (int, float)):
        val = float(raw_text)
        return (val if val > 0 else None), default_currency

    text = " ".join(str(raw_text).split()).strip()
    if not text:
        return None, default_currency

    detected_currency = default_currency
    lowered = text.lower()
    for token, code in CURRENCY_SYMBOLS.items():
        if token in lowered or token in text:
            detected_currency = code
            break

    # Match numbers like 1,29,999.00 or 29.99 or 499
    match = re.search(r"(\d[\d,]*(?:\.\d{1,2})?)", text)
    if not match:
        return None, detected_currency

    numeric_str = match.group(1).replace(",", "")
    try:
        price = float(numeric_str)
    except ValueError:
        return None, detected_currency

    if price <= 0:
        return None, detected_currency
    return round(price, 2), detected_currency


def fetch_html(url: str, timeout: int = 20) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ScrapeError("Please enter a valid http:// or https:// product URL.")

    cookie_jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Cache-Control": "no-cache",
        "Upgrade-Insecure-Requests": "1",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
            encoding = (resp.headers.get("Content-Encoding") or "").lower()
            if "gzip" in encoding:
                raw_bytes = gzip.decompress(raw_bytes)
            elif "deflate" in encoding:
                raw_bytes = zlib.decompress(raw_bytes)
            charset = resp.headers.get_content_charset() or "utf-8"
            return raw_bytes.decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in {403, 429, 503, 529}:
            raise ScrapeError(
                f"Website returned HTTP {exc.code} (rate-limited or anti-bot protection). "
                "Try increasing the check interval or checking again later."
            ) from exc
        raise ScrapeError(f"HTTP error {exc.code} while fetching page.") from exc
    except urllib.error.URLError as exc:
        raise ScrapeError(f"Network error while fetching page: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ScrapeError("Timed out while waiting for the website to respond.") from exc


def _first_text(tree: lxml_html.HtmlElement, xpaths: list[str]) -> str:
    for xp in xpaths:
        try:
            nodes = tree.xpath(xp)
        except Exception:
            continue
        for node in nodes:
            if isinstance(node, str):
                cleaned = " ".join(node.split()).strip()
            else:
                cleaned = " ".join(node.text_content().split()).strip()
            if cleaned:
                return cleaned
    return ""


def _first_attr(tree: lxml_html.HtmlElement, xpaths: list[str]) -> str:
    return _first_text(tree, xpaths)


def _css_to_xpath(selector: str) -> str:
    """Convert common CSS selectors (#id, .cls, tag.cls, [attr=val], descendant) to XPath."""
    try:
        from lxml.cssselect import CSSSelector  # type: ignore

        return CSSSelector(selector).path
    except Exception:
        pass

    parts = selector.strip().split()
    xpath_parts: list[str] = []
    for part in parts:
        attr_match = re.match(r'^([a-zA-Z0-9*_-]*)\[([a-zA-Z0-9_-]+)=["\']?([^"\'\]]+)["\']?\]$', part)
        if attr_match:
            tag = attr_match.group(1) or "*"
            attr = attr_match.group(2)
            val = attr_match.group(3)
            xpath_parts.append(f"{tag}[@{attr}='{val}']")
            continue

        tag = "*"
        predicates: list[str] = []
        working = part
        if "#" in working:
            before_hash, after_hash = working.split("#", 1)
            if before_hash and "." not in before_hash:
                tag = before_hash
            elif "." in before_hash:
                tag_part, *cls_parts = before_hash.split(".")
                tag = tag_part or "*"
                for c in cls_parts:
                    if c:
                        predicates.append(f"contains(concat(' ', normalize-space(@class), ' '), ' {c} ')")
            id_part, *cls_parts = after_hash.split(".")
            if id_part:
                predicates.append(f"@id='{id_part}'")
            for c in cls_parts:
                if c:
                    predicates.append(f"contains(concat(' ', normalize-space(@class), ' '), ' {c} ')")
        elif "." in working:
            tag_part, *cls_parts = working.split(".")
            tag = tag_part or "*"
            for c in cls_parts:
                if c:
                    predicates.append(f"contains(concat(' ', normalize-space(@class), ' '), ' {c} ')")
        else:
            tag = working

        pred_str = f"[{' and '.join(predicates)}]" if predicates else ""
        xpath_parts.append(f"{tag}{pred_str}")

    return "//" + "//".join(xpath_parts)


def _extract_json_ld_products(tree: lxml_html.HtmlElement) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    scripts = tree.xpath('//script[@type="application/ld+json"]/text()')
    for raw in scripts:
        raw = raw.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue

        queue: list[Any] = payload if isinstance(payload, list) else [payload]
        while queue:
            item = queue.pop(0)
            if not isinstance(item, dict):
                continue
            if "@graph" in item and isinstance(item["@graph"], list):
                queue.extend(item["@graph"])
            item_type = item.get("@type", "")
            types = item_type if isinstance(item_type, list) else [item_type]
            if any(str(t).lower() == "product" for t in types):
                products.append(item)
    return products


def _parse_json_ld_fields(
    tree: lxml_html.HtmlElement,
    default_currency: str,
) -> tuple[str, float | None, str, str, str]:
    for item in _extract_json_ld_products(tree):
        name = str(item.get("name") or "").strip()
        image_raw = item.get("image")
        image_url = ""
        if isinstance(image_raw, list) and image_raw:
            image_url = str(image_raw[0])
        elif isinstance(image_raw, dict):
            image_url = str(image_raw.get("url") or "")
        elif isinstance(image_raw, str):
            image_url = image_raw

        offers = item.get("offers")
        offer_list = offers if isinstance(offers, list) else ([offers] if isinstance(offers, dict) else [])
        for offer in offer_list:
            if not isinstance(offer, dict):
                continue
            raw_price = offer.get("price") or offer.get("lowPrice") or offer.get("highPrice")
            curr = str(offer.get("priceCurrency") or default_currency).upper()
            price, parsed_curr = parse_price(raw_price, curr)
            avail_raw = str(offer.get("availability") or "")
            availability = "Out of Stock" if "outofstock" in avail_raw.lower() else "In Stock"
            if price is not None:
                return name, price, parsed_curr, image_url, availability
    return "", None, default_currency, "", "Unknown"


def _extract_meta_fields(tree: lxml_html.HtmlElement, default_currency: str) -> tuple[str, float | None, str, str]:
    title = _first_attr(
        tree,
        [
            '//meta[@property="og:title"]/@content',
            '//meta[@name="twitter:title"]/@content',
            "//title/text()",
        ],
    )
    image = _first_attr(
        tree,
        [
            '//meta[@property="og:image"]/@content',
            '//meta[@name="twitter:image"]/@content',
        ],
    )
    raw_price = _first_attr(
        tree,
        [
            '//meta[@property="product:price:amount"]/@content',
            '//meta[@property="og:price:amount"]/@content',
            '//meta[@itemprop="price"]/@content',
            '//*[@itemprop="price"]/@content',
            '//*[@itemprop="price"]/text()',
        ],
    )
    meta_currency = _first_attr(
        tree,
        [
            '//meta[@property="product:price:currency"]/@content',
            '//meta[@property="og:price:currency"]/@content',
            '//*[@itemprop="priceCurrency"]/@content',
        ],
    )
    price, currency = parse_price(raw_price, meta_currency or default_currency)
    return title, price, currency, image


def _extract_amazon(tree: lxml_html.HtmlElement, html: str, default_currency: str) -> tuple[str, float | None, str, str, str]:
    lowered = html.lower()
    if "validatecaptcha" in lowered or "enter the characters you see below" in lowered or "robot check" in lowered:
        raise ScrapeError("Amazon blocked this request with a CAPTCHA check. Try again later.")

    name = _first_text(tree, ['//*[@id="productTitle"]', '//*[@id="title"]'])
    price_text = _first_text(
        tree,
        [
            '//*[@id="corePriceDisplay_desktop_feature_div"]//*[contains(@class,"a-offscreen")]',
            '//*[@id="corePrice_feature_div"]//*[contains(@class,"a-offscreen")]',
            '//*[@id="apex_desktop"]//*[contains(@class,"a-offscreen")]',
            '//*[@id="tp_price_block_total_price_ww"]//*[contains(@class,"a-offscreen")]',
            '//*[@id="priceblock_dealprice"]',
            '//*[@id="priceblock_ourprice"]',
            '//*[@id="price_inside_buybox"]',
            '//*[contains(@class,"priceToPay")]//*[contains(@class,"a-offscreen")]',
            '//*[contains(@class,"a-price")]/*[contains(@class,"a-offscreen")]',
        ],
    )
    if not price_text:
        whole = _first_text(tree, ['//*[contains(@class,"a-price-whole")]'])
        frac = _first_text(tree, ['//*[contains(@class,"a-price-fraction")]'])
        if whole:
            clean_whole = whole.rstrip(".").strip()
            price_text = f"{clean_whole}.{frac}" if frac else clean_whole

    price, currency = parse_price(price_text, default_currency)
    image = _first_attr(
        tree,
        [
            '//*[@id="landingImage"]/@data-old-hires',
            '//*[@id="landingImage"]/@src',
            '//*[@id="imgBlkFront"]/@src',
        ],
    )
    avail_text = _first_text(tree, ['//*[@id="availability"]'])
    availability = "In Stock"
    if avail_text:
        low_avail = avail_text.lower()
        if "unavailable" in low_avail or "out of stock" in low_avail:
            availability = "Out of Stock"
        else:
            availability = "In Stock"

    return name, price, currency, image, availability


def _extract_flipkart(tree: lxml_html.HtmlElement, html: str, default_currency: str) -> tuple[str, float | None, str, str, str]:
    name = _first_text(
        tree,
        [
            '//span[contains(@class,"VU-ZEz")]',
            '//span[contains(@class,"B_NuCI")]',
            "//h1",
        ],
    )
    price_text = _first_text(
        tree,
        [
            '//div[contains(@class,"Nx9bqj") and contains(@class,"CxhGGd")]',
            '//div[contains(@class,"Nx9bqj")]',
            '//div[contains(@class,"_30jeq3") and contains(@class,"_16Jk6d")]',
            '//div[contains(@class,"_30jeq3")]',
        ],
    )
    price, currency = parse_price(price_text, default_currency)
    image = _first_attr(
        tree,
        [
            '//img[contains(@class,"DByuf4")]/@src',
            '//img[contains(@class,"_396cs4")]/@src',
        ],
    )
    visible_text = " ".join(
        tree.xpath("//body//*[not(self::script) and not(self::style)]/text()")
    ).lower()

    if "sold out" in visible_text or "currently unavailable" in visible_text or "notify me" in visible_text:
        availability = "Out of Stock"
    else:
        availability = "In Stock"
    return name, price, currency, image, availability


def _extract_bookswagon(tree: lxml_html.HtmlElement, default_currency: str) -> tuple[str, float | None, str, str, str]:
    name = _first_text(
        tree,
        [
            '//*[@id="ctl00_phBody_ProductDetail_lblTitle"]',
            '//*[contains(@id,"lblTitle")]',
            "//h1",
        ],
    )
    price_text = _first_text(
        tree,
        [
            '//*[@id="ctl00_phBody_ProductDetail_lblourPrice"]',
            '//*[contains(@id,"lblourPrice")]',
            '//*[contains(@class,"our-price")]',
            '//*[contains(@class,"sell-price")]',
            '//*[contains(@class,"price-box")]//*[contains(@class,"price")]',
        ],
    )
    price, currency = parse_price(price_text, default_currency)
    image = _first_attr(
        tree,
        [
            '//*[@id="ctl00_phBody_ProductDetail_imgProduct"]/@src',
            '//*[contains(@id,"imgProduct")]/@src',
        ],
    )
    avail_text = _first_text(
        tree,
        [
            '//*[@id="ctl00_phBody_ProductDetail_lblAvailable"]',
            '//*[contains(@id,"lblAvailable")]',
        ],
    )
    availability = "Out of Stock" if "out of stock" in avail_text.lower() or "unavailable" in avail_text.lower() else "In Stock"
    return name, price, currency, image, availability


def extract_product_data(html: str, url: str, custom_selector: str = "") -> ScrapedProduct:
    if not html or not html.strip():
        raise ScrapeError("Received an empty response from the website.")

    site = detect_site(url)
    default_currency = default_currency_for_url(url)
    tree = lxml_html.fromstring(html)

    ld_name, ld_price, ld_curr, ld_img, ld_avail = _parse_json_ld_fields(tree, default_currency)
    meta_name, meta_price, meta_curr, meta_img = _extract_meta_fields(tree, default_currency)

    name = ""
    price: float | None = None
    currency = default_currency
    image_url = ""
    availability = "In Stock"

    if custom_selector.strip():
        selector = custom_selector.strip()
        xpath_expr = selector if selector.startswith(("/", "(")) else _css_to_xpath(selector)
        custom_text = _first_text(tree, [xpath_expr])
        price, currency = parse_price(custom_text, default_currency)

    if price is None:
        if site == "amazon":
            name, price, currency, image_url, availability = _extract_amazon(tree, html, default_currency)
        elif site == "flipkart":
            name, price, currency, image_url, availability = _extract_flipkart(tree, html, default_currency)
        elif site == "bookswagon":
            name, price, currency, image_url, availability = _extract_bookswagon(tree, default_currency)

    # Fallback / merge with JSON-LD & Meta & generic CSS/XPath patterns
    if price is None and ld_price is not None:
        price, currency, availability = ld_price, ld_curr, ld_avail
    if price is None and meta_price is not None:
        price, currency = meta_price, meta_curr
    if price is None:
        generic_price_text = _first_text(
            tree,
            [
                '//*[contains(@class,"product-price")]',
                '//*[contains(@class,"selling-price")]',
                '//*[contains(@class,"offer-price")]',
                '//*[contains(@class,"our-price")]',
                '//*[contains(@id,"price")]',
                '//*[contains(@class,"price")]',
            ],
        )
        price, currency = parse_price(generic_price_text, default_currency)

    if not name:
        name = ld_name or meta_name or _first_text(tree, ["//h1"]) or url
    if not image_url:
        image_url = ld_img or meta_img
    if availability == "Unknown" and ld_avail != "Unknown":
        availability = ld_avail

    if image_url.startswith("//"):
        image_url = "https:" + image_url
    elif image_url.startswith("/"):
        parsed = urllib.parse.urlparse(url)
        image_url = f"{parsed.scheme}://{parsed.netloc}{image_url}"

    if price is None:
        visible_text = " ".join(
            tree.xpath("//body//*[not(self::script) and not(self::style)]/text()")
        ).lower()
        title_text = _first_text(tree, ["//title/text()"]).lower()
        combined_visible = f"{title_text} {visible_text}"
        if (
            "are you a human" in combined_visible
            or "verify you are human" in combined_visible
            or "recaptcha" in html.lower()
            or "g-recaptcha" in html.lower()
        ):
            raise ScrapeError(f"{site.title()} returned an anti-bot verification page.")
        raise ScrapeError(
            f"Could not locate the product price on {site.title()}. "
            "If this is a custom store, try adding a CSS or XPath price selector."
        )

    return ScrapedProduct(
        url=url,
        site=site,
        name=name[:240],
        price=price,
        currency=currency,
        image_url=image_url,
        availability=availability,
    )


def scrape_product(url: str, custom_selector: str = "") -> ScrapedProduct:
    html = fetch_html(url)
    return extract_product_data(html, url, custom_selector=custom_selector)
