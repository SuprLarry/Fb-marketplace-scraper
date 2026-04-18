import base64
from pathlib import Path

import anthropic

_MEDIA_TYPES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def identify_item_from_image(image_path: str) -> str:
    """Use Claude Vision to identify the product shown in *image_path*.

    Returns a search-ready product name (e.g. 'Sony WH-1000XM5 headphones').
    Raises FileNotFoundError or ValueError for bad input.
    """
    path = Path(image_path)
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    ext = path.suffix.lower()
    media_type = _MEDIA_TYPES.get(ext)
    if media_type is None:
        raise ValueError(
            f"Unsupported image format '{ext}'. Supported: {', '.join(_MEDIA_TYPES)}"
        )

    image_data = base64.standard_b64encode(path.read_bytes()).decode("utf-8")

    client = anthropic.Anthropic()
    response = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=150,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": image_data,
                        },
                    },
                    {
                        "type": "text",
                        "text": (
                            "What specific product is shown in this image? "
                            "Give me a concise search query suitable for Facebook Marketplace "
                            "(e.g. 'iPhone 14 Pro Max 256GB', 'Trek FX3 bicycle', "
                            "'Sony WH-1000XM5 headphones'). "
                            "Reply with ONLY the product name — no extra words."
                        ),
                    },
                ],
            }
        ],
    )
    return response.content[0].text.strip()
