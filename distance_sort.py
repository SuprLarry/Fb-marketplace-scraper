import math
import time
from typing import Dict, List, Optional, Tuple

from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut, GeocoderServiceError

from models import Listing

_geolocator = Nominatim(user_agent="fb_marketplace_scraper_v1")


def _geocode(address: str) -> Optional[Tuple[float, float]]:
    """Geocode an address string → (lat, lon) or None."""
    for attempt in range(3):
        try:
            loc = _geolocator.geocode(address, timeout=10)
            if loc:
                return loc.latitude, loc.longitude
            return None
        except GeocoderTimedOut:
            time.sleep(2 ** attempt)
        except GeocoderServiceError:
            return None
    return None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres between two lat/lon points."""
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def sort_listings_by_distance(
    listings: List[Listing],
    reference_address: str,
) -> List[Listing]:
    """Geocode each listing's location, compute distance from *reference_address*,
    and return listings sorted nearest-first.

    Listings whose location cannot be geocoded sort to the end.
    Nominatim requires ≤1 req/s; a 1.1 s sleep is applied between calls,
    with a local cache to avoid re-geocoding the same city string.
    """
    ref = _geocode(reference_address)
    if ref is None:
        return listings

    ref_lat, ref_lon = ref
    cache: Dict[str, Optional[Tuple[float, float]]] = {}

    for listing in listings:
        loc_key = listing.location.strip()
        if not loc_key:
            continue
        if loc_key not in cache:
            time.sleep(1.1)  # Nominatim rate limit: 1 req/s
            cache[loc_key] = _geocode(loc_key)
        coords = cache[loc_key]
        if coords:
            listing.lat, listing.lon = coords
            listing.distance_from_address_km = _haversine_km(
                ref_lat, ref_lon, listing.lat, listing.lon
            )

    return sorted(
        listings,
        key=lambda l: (
            l.distance_from_address_km is None,
            l.distance_from_address_km or 0.0,
        ),
    )
