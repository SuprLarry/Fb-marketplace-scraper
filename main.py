#!/usr/bin/env python3
"""
FB Marketplace Scraper
  - Scrape listings by keyword or by image
  - Compare listed price to new retail price (via Claude)
  - Sort results by distance from any address (via Nominatim geocoding)

Setup (one-time):
  pip install -r requirements.txt
  playwright install chromium
  cp .env.example .env          # add your ANTHROPIC_API_KEY
  python main.py --login        # log in to Facebook (saves session)

Usage examples:
  python main.py --query "mountain bike" --address "Seattle, WA" --sort-by distance
  python main.py --query "ps5" --compare-prices --sort-by savings
  python main.py --image /path/to/photo.jpg --address "Austin, TX" --compare-prices
  python main.py --query "iphone 13" --max-results 20 --sort-by price
"""

import asyncio
import sys
import argparse

from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, TextColumn

from models import Listing
from scraper import scrape_marketplace, login_interactive
from price_compare import get_new_price
from distance_sort import sort_listings_by_distance
from image_analyzer import identify_item_from_image

load_dotenv()
console = Console()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python main.py",
        description="Scrape Facebook Marketplace, compare prices, sort by distance.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--login", action="store_true",
                   help="Open browser so you can log in to Facebook (one-time setup)")
    p.add_argument("--query", "-q", metavar="TERM",
                   help="Search keyword(s) for FB Marketplace")
    p.add_argument("--image", "-i", metavar="FILE",
                   help="Image file — Claude identifies the item and uses it as the search query")
    p.add_argument("--address", "-a", metavar="ADDR",
                   help="Reference address for distance sorting (e.g. '123 Main St, Seattle, WA')")
    p.add_argument("--compare-prices", "-c", action="store_true",
                   help="Look up new retail price for each listing and show savings %%")
    p.add_argument(
        "--sort-by",
        choices=["price", "distance", "savings", "none"],
        default="none",
        help="Sort order for results (default: none / FB order)",
    )
    p.add_argument("--max-results", "-n", type=int, default=30, metavar="N",
                   help="Maximum listings to fetch (default: 30)")
    return p


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _fmt_price(val: float | None, fallback: str) -> str:
    return f"${val:,.2f}" if val is not None else fallback


def display_results(
    listings: list[Listing],
    show_prices: bool,
    show_distance: bool,
) -> None:
    if not listings:
        console.print("[yellow]No listings found.[/yellow]")
        return

    title = f"FB Marketplace — {len(listings)} listing(s)"
    table = Table(title=title, show_lines=True, highlight=True)

    table.add_column("#", style="dim", width=3, justify="right")
    table.add_column("Title", min_width=24, max_width=42, no_wrap=False)
    table.add_column("Listed", justify="right", min_width=8)

    if show_prices:
        table.add_column("New Price", justify="right", min_width=9)
        table.add_column("Savings", justify="right", min_width=8)

    table.add_column("Location", min_width=14, max_width=22)

    if show_distance:
        table.add_column("Distance", justify="right", min_width=9)

    table.add_column("Link", min_width=10)

    for idx, lst in enumerate(listings, 1):
        listed = _fmt_price(lst.price, lst.price_str)
        row: list[str] = [str(idx), lst.title, listed]

        if show_prices:
            new_p = _fmt_price(lst.new_price, "N/A")
            if lst.savings_pct is None:
                savings_str = "N/A"
            elif lst.savings_pct >= 50:
                savings_str = f"[bold green]{lst.savings_pct:.0f}%[/bold green]"
            elif lst.savings_pct >= 20:
                savings_str = f"[green]{lst.savings_pct:.0f}%[/green]"
            elif lst.savings_pct < 0:
                savings_str = f"[red]{lst.savings_pct:.0f}%[/red]"  # overpriced
            else:
                savings_str = f"{lst.savings_pct:.0f}%"
            row.extend([new_p, savings_str])

        row.append(lst.location or "—")

        if show_distance:
            if lst.distance_from_address_km is not None:
                row.append(f"{lst.distance_from_address_km:.1f} km")
            else:
                row.append("—")

        row.append(lst.url)
        table.add_row(*row)

    console.print(table)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def run(args: argparse.Namespace) -> None:
    # ── Login flow ──────────────────────────────────────────────────────────
    if args.login:
        console.print("[bold cyan]Opening Facebook login…[/bold cyan]")
        await login_interactive()
        console.print("[green]Done — you can now run searches.[/green]")
        return

    if not args.query and not args.image:
        console.print("[red]Provide --query and/or --image. Use --help for examples.[/red]")
        sys.exit(1)

    need_prices = args.compare_prices or args.sort_by == "savings"
    need_distance = bool(args.address) or args.sort_by == "distance"

    # ── Image → query ────────────────────────────────────────────────────────
    query = args.query or ""
    if args.image:
        with console.status("[bold]Analyzing image with Claude…[/bold]"):
            identified = identify_item_from_image(args.image)
        console.print(f"[green]Image identified as:[/green] {identified}")
        query = f"{query} {identified}".strip()

    # ── Scrape ───────────────────────────────────────────────────────────────
    console.print(f"\n[bold]Searching FB Marketplace for:[/bold] {query}\n")

    with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as bar:
        task = bar.add_task(f"Fetching listings (0 / {args.max_results})…")

        def on_progress(n: int) -> None:
            bar.update(task, description=f"Fetching listings ({n} / {args.max_results})…")

        try:
            listings = await scrape_marketplace(
                query, max_results=args.max_results, progress_cb=on_progress
            )
        except RuntimeError as exc:
            console.print(f"[red]{exc}[/red]")
            sys.exit(1)

    console.print(f"[green]Found {len(listings)} listing(s).[/green]\n")

    if not listings:
        return

    # ── Price comparison ─────────────────────────────────────────────────────
    if need_prices:
        with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as bar:
            task = bar.add_task(f"Looking up retail prices (0 / {len(listings)})…")
            for i, lst in enumerate(listings, 1):
                lst.new_price = get_new_price(lst.title)
                lst.compute_savings()
                bar.update(task, description=f"Looking up retail prices ({i} / {len(listings)})…")

    # ── Distance sort ────────────────────────────────────────────────────────
    if need_distance:
        if not args.address:
            console.print("[yellow]--address is required for distance sorting.[/yellow]")
        else:
            with console.status("[bold]Geocoding listing locations…[/bold]"):
                listings = sort_listings_by_distance(listings, args.address)

    # ── Final sort ───────────────────────────────────────────────────────────
    if args.sort_by == "price":
        listings.sort(key=lambda l: (l.price is None, l.price or 0.0))
    elif args.sort_by == "savings":
        listings.sort(key=lambda l: (l.savings_pct is None, -(l.savings_pct or 0.0)))
    elif args.sort_by == "distance":
        listings.sort(
            key=lambda l: (l.distance_from_address_km is None, l.distance_from_address_km or 0.0)
        )

    # ── Display ──────────────────────────────────────────────────────────────
    display_results(
        listings,
        show_prices=need_prices,
        show_distance=need_distance and bool(args.address),
    )


def main() -> None:
    args = build_parser().parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
