import asyncio
import json
import re
import random
from pathlib import Path
from typing import List, Optional, Callable

from playwright.async_api import async_playwright, Page, BrowserContext

from models import Listing

PROFILE_DIR = Path.home() / ".fb_marketplace_scraper" / "browser_profile"
FB_BASE = "https://www.facebook.com"


def _parse_price(text: str) -> Optional[float]:
    cleaned = re.sub(r"[^\d.]", "", text)
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def _extract_from_json(data, seen_ids: set, out: List[Listing]) -> None:
    """Recursively walk FB GraphQL JSON looking for marketplace listing objects."""
    if isinstance(data, dict):
        typename = data.get("__typename", "")
        # FB uses several typenames depending on the query/feed variant
        if typename in (
            "MarketplaceListing",
            "MarketplaceFeedListingItem",
            "MarketplaceSearchFeedItem",
        ):
            _parse_listing_node(data.get("listing", data), seen_ids, out)
        else:
            for v in data.values():
                _extract_from_json(v, seen_ids, out)
    elif isinstance(data, list):
        for item in data:
            _extract_from_json(item, seen_ids, out)


def _parse_listing_node(node: dict, seen_ids: set, out: List[Listing]) -> None:
    listing_id = node.get("id")
    if not listing_id or listing_id in seen_ids:
        return
    seen_ids.add(listing_id)

    title = node.get("marketplace_listing_title") or node.get("name") or ""
    if not title:
        return

    price_info = node.get("listing_price") or {}
    price_str = price_info.get("formatted_amount") or price_info.get("amount") or "N/A"
    price = _parse_price(price_str)

    location = (
        node.get("location_text")
        or node.get("location", {}).get("reverse_geocode", {}).get("city_page", {}).get("display_name")
        or node.get("location", {}).get("reverse_geocode", {}).get("city")
        or ""
    )

    distance_miles: Optional[float] = None
    raw_dist = node.get("distance_in_miles")
    if raw_dist is not None:
        try:
            distance_miles = float(raw_dist)
        except (ValueError, TypeError):
            pass

    photo = node.get("primary_listing_photo") or {}
    image_url = photo.get("image", {}).get("uri", "") if photo else ""

    out.append(
        Listing(
            id=listing_id,
            title=title,
            price=price,
            price_str=price_str,
            location=location,
            image_url=image_url,
            url=f"{FB_BASE}/marketplace/item/{listing_id}/",
            distance_miles=distance_miles,
        )
    )


async def _dom_fallback(page: Page, seen_ids: set, out: List[Listing]) -> None:
    """DOM-level fallback when GraphQL interception yields nothing."""
    links = await page.query_selector_all('a[href*="/marketplace/item/"]')
    for link in links:
        href = await link.get_attribute("href") or ""
        m = re.search(r"/marketplace/item/(\d+)", href)
        if not m:
            continue
        listing_id = m.group(1)
        if listing_id in seen_ids:
            continue
        seen_ids.add(listing_id)

        # Title: first reasonably-sized span
        spans = await link.query_selector_all("span")
        title = ""
        price_str = "N/A"
        for span in spans:
            text = (await span.inner_text()).strip()
            if not text:
                continue
            if "$" in text and len(text) < 25 and price_str == "N/A":
                price_str = text
            elif len(text) > 3 and not title:
                title = text

        img = await link.query_selector("img")
        image_url = (await img.get_attribute("src") or "") if img else ""

        if not title:
            continue

        out.append(
            Listing(
                id=listing_id,
                title=title,
                price=_parse_price(price_str),
                price_str=price_str,
                location="",
                image_url=image_url,
                url=f"{FB_BASE}/marketplace/item/{listing_id}/",
            )
        )


async def _make_context(playwright):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return await playwright.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        headless=False,
        args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1280, "height": 900},
    )


async def login_interactive() -> None:
    """Open a persistent browser so the user can log in; saves the session."""
    async with async_playwright() as p:
        context = await _make_context(p)
        page = await context.new_page()
        await page.goto(f"{FB_BASE}/login")
        print("\nLog in to Facebook in the browser window that just opened.")
        print("The window will close automatically once you're logged in.\n")
        try:
            await page.wait_for_url(
                lambda url: "login" not in url and "facebook.com" in url,
                timeout=180_000,
            )
            print("Login detected — session saved!")
        except Exception:
            print("Timed out. If you finished logging in, your session was still saved.")
        await context.close()


async def scrape_marketplace(
    query: str,
    max_results: int = 30,
    progress_cb: Optional[Callable[[int], None]] = None,
) -> List[Listing]:
    """Scrape FB Marketplace for *query* and return up to *max_results* Listing objects."""
    listings: List[Listing] = []
    seen_ids: set = set()

    async with async_playwright() as p:
        context = await _make_context(p)
        page = await context.new_page()

        # Primary strategy: intercept GraphQL JSON responses
        async def on_response(response):
            if "graphql" in response.url and response.status == 200:
                try:
                    body = await response.json()
                    _extract_from_json(body, seen_ids, listings)
                except Exception:
                    pass

        page.on("response", on_response)

        search_url = f"{FB_BASE}/marketplace/search/?query={query}&exact=false"
        try:
            await page.goto(search_url, wait_until="networkidle", timeout=40_000)
        except Exception:
            # networkidle can time out on slow connections — that's fine
            pass

        # Redirect to login means session not found
        if "login" in page.url:
            await context.close()
            raise RuntimeError(
                "Not logged in to Facebook. Run first:\n  python main.py --login"
            )

        await asyncio.sleep(2)

        # Scroll to trigger more GraphQL requests
        max_scrolls = max(4, max_results // 6)
        stale = 0
        for _ in range(max_scrolls):
            if len(listings) >= max_results:
                break
            prev = len(listings)
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(random.uniform(2.0, 3.5))
            if len(listings) == prev:
                stale += 1
                if stale >= 3:
                    break
            else:
                stale = 0
            if progress_cb:
                progress_cb(min(len(listings), max_results))

        # Fallback to DOM if GraphQL gave nothing
        if not listings:
            await _dom_fallback(page, seen_ids, listings)

        await context.close()

    return listings[:max_results]
