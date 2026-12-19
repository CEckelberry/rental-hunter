"""Listing data model. One Listing = one physical home, possibly seen on several sites."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .normalize import clean_unit  # noqa: F401  (lives in normalize with the rest of the address cleanup)


@dataclass
class Listing:
    key: str                                  # dedupe key from normalized address (or source id fallback)
    address: str = ""
    unit: str = ""
    city: str = ""
    zip: str = ""
    price: int | None = None
    beds: float | None = None
    baths: float | None = None
    sqft: int | None = None
    property_type: str = "unknown"            # single_family | townhouse | condo | duplex | apartment | unknown
    pets: str = "unknown"                     # dogs_ok | small_dogs_only | cats_only | no_pets | unknown
    available_date: str = ""
    description: str = ""
    photos: list[str] = field(default_factory=list)
    urls: dict[str, str] = field(default_factory=dict)  # source -> url
    sources: list[str] = field(default_factory=list)
    # Which kinds of alert email this home arrived in: "search" = a saved-search alert, which honors the
    # site's filters (dogs allowed, beds, price); "recommendation" = a portal's marketing email
    # ("recommended for you", "new this week"), which ignores them.
    alert_kinds: list[str] = field(default_factory=list)
    lat: float | None = None
    lon: float | None = None

    # lifecycle
    first_seen: str = ""
    last_seen: str = ""
    price_history: list[dict[str, Any]] = field(default_factory=list)
    status: str = "active"                    # active | stale | filtered | delisted
    filter_reason: str = ""
    flags: list[str] = field(default_factory=list)

    # enrichment
    geo: dict[str, Any] = field(default_factory=dict)       # freeway/street/rail facts
    walk: dict[str, Any] = field(default_factory=dict)      # walk/transit/bike scores
    details_checked: list[str] = field(default_factory=list)  # sources whose listing page we've read
    listed_checked_at: str = ""               # last time we asked the listing pages if it's still for rent
    ai: dict[str, Any] = field(default_factory=dict)        # Claude's ratings + notes
    score: float | None = None
    breakdown: dict[str, float] = field(default_factory=dict)
    scored_price: int | None = None
    notified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Listing":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def display_address(self) -> str:
        u = clean_unit(self.unit)
        unit = f" #{u}" if u else ""
        city = f", {self.city}" if self.city else ""
        return f"{self.address}{unit}{city}".strip(", ")

    def primary_url(self) -> str:
        for s in ("redfin", "zillow", "realtor", "hotpads", "trulia", "craigslist", "apartments", "zumper"):
            if s in self.urls:
                return self.urls[s]
        return next(iter(self.urls.values()), "")
