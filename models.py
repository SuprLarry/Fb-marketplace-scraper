from dataclasses import dataclass
from typing import Optional


@dataclass
class Listing:
    id: str
    title: str
    price: Optional[float]
    price_str: str
    location: str
    image_url: str
    url: str
    distance_miles: Optional[float] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    distance_from_address_km: Optional[float] = None
    new_price: Optional[float] = None
    savings_pct: Optional[float] = None

    def compute_savings(self) -> None:
        if self.price is not None and self.new_price is not None and self.new_price > 0:
            self.savings_pct = ((self.new_price - self.price) / self.new_price) * 100
