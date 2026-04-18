import re
from typing import Optional

import anthropic


def get_new_price(item_title: str) -> Optional[float]:
    """Ask Claude for a typical new retail USD price for the given item title.

    Returns a float on success, None if the item is too vague or unrecognized.
    Uses claude-haiku for speed and low cost since this is called per-listing.
    """
    client = anthropic.Anthropic()
    msg = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=80,
        messages=[
            {
                "role": "user",
                "content": (
                    f"What is the typical NEW retail price in USD for this item: {item_title}\n"
                    "Reply with ONLY a plain number like 299.99. "
                    "If the item description is too vague to price, reply: unknown"
                ),
            }
        ],
    )
    text = msg.content[0].text.strip()
    if text.lower().startswith("unknown"):
        return None
    # Pull the first numeric token out of the response
    cleaned = re.sub(r"[^\d.]", "", text.split()[0] if text.split() else text)
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None
