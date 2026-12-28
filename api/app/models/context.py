from __future__ import annotations
import copy, uuid
from datetime import datetime, timezone
from typing import Any

CATEGORIES = ["flight", "hotel", "transfer", "car_rental", "activities", "itinerary"]
SLOT_SECTIONS = ["shared", "flight", "hotel", "transfer", "car_rental", "activities", "itinerary"]

ALLOWED_PATHS = [
    "shared.origin_city", "shared.destination_city", "shared.extra_destinations", "shared.start_date",
    "shared.end_date", "shared.flexible_dates", "shared.party", "shared.budget", "shared.trip_style",
    "flight.trip_type", "flight.cabin", "flight.nonstop_only", "flight.preferred_airlines",
    "flight.departure_time_pref", "flight.origin_airport", "flight.destination_airport",
    "hotel.city", "hotel.check_in", "hotel.check_out", "hotel.area", "hotel.room_type",
    "hotel.room_count", "hotel.star_rating_min", "hotel.amenities",
    "transfer.direction", "transfer.flight_number", "transfer.airport", "transfer.address",
    "transfer.pickup_time", "transfer.vehicle_type", "transfer.passengers", "transfer.luggage_count",
    "car_rental.drives", "car_rental.has_license", "car_rental.driver_age", "car_rental.car_class",
    "car_rental.transmission", "car_rental.pickup_location", "car_rental.pickup_datetime",
    "car_rental.dropoff_location", "car_rental.dropoff_datetime",
    "activities.interests", "activities.pace", "activities.dates", "activities.kid_friendly",
    "itinerary.pace", "itinerary.must_see", "itinerary.day_count",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def make_slot(value: Any, provenance: str = "user_stated", source: str = "turn:0",
              confirmed: bool | None = None, derived_from: list[str] | None = None) -> dict:
    if confirmed is None:
        confirmed = provenance == "user_stated"
    return {
        "value": value,
        "provenance": provenance,
        "source": source,
        "confirmed": confirmed,
        "updated_at": now_iso(),
        "derived_from": derived_from,
    }


def empty_context(session_id: str, user_id: str | None = None, tz: str | None = None) -> dict:
    t = now_iso()
    return {
        "v": 1,
        "session_id": session_id,
        "user_id": user_id,
        "revision": 0,
        "created_at": t,
        "updated_at": t,
        "client_timezone": tz,
        "shared": {},
        "flight": {},
        "hotel": {},
        "transfer": {},
        "car_rental": {},
        "activities": {},
        "itinerary": {},
        "results": {c: {"status": "none", "result_id": None, "card_id": None, "input_hash": None,
                        "source": None, "valid_from_revision": None, "stale_reason": None, "fetched_at": None}
                    for c in CATEGORIES},
        "selections": {c: ([] if c in ("transfer", "activities") else None) for c in ["flight", "hotel", "transfer", "car_rental", "activities"]},
        "ground_plan": {"mode": "undecided", "car_trigger": "none",
                        "suppression_reason": None, "choice_presented_at_revision": None},
        "bookings": [],
        "pending": {"clarification": None, "refresh_offer": None, "booking_quote_id": None},
    }


def get_slot(ctx: dict, path: str) -> dict | None:
    sec, key = path.split(".", 1)
    return ctx.get(sec, {}).get(key)


def set_slot(ctx: dict, path: str, slot: dict):
    sec, key = path.split(".", 1)
    ctx.setdefault(sec, {})[key] = slot


def del_slot(ctx: dict, path: str):
    sec, key = path.split(".", 1)
    ctx.get(sec, {}).pop(key, None)


def slot_value(ctx: dict, path: str, default=None):
    s = get_slot(ctx, path)
    return s.get("value") if s else default


def bump_revision(ctx: dict):
    ctx["revision"] = int(ctx.get("revision", 0)) + 1
    ctx["updated_at"] = now_iso()


def place(name: str, iata: str | None = None) -> dict:
    return {"name": name, "country_code": None, "iata_city": iata, "airports": [iata] if iata else [], "region": None}


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


# City -> airport mapping used for derivation and fixtures
AIRPORTS = {
    "SFO": ("San Francisco", "SFO", "America/Los_Angeles"),
    "San Francisco": ("San Francisco", "SFO", "America/Los_Angeles"),
    "Tokyo": ("Tokyo", "HND", "Asia/Tokyo"),
    "TYO": ("Tokyo", "HND", "Asia/Tokyo"),
    "HND": ("Tokyo", "HND", "Asia/Tokyo"),
    "NRT": ("Tokyo", "NRT", "Asia/Tokyo"),
    "Boston": ("Boston", "BOS", "America/New_York"),
    "BOS": ("Boston", "BOS", "America/New_York"),
    "London": ("London", "LHR", "Europe/London"),
    "LHR": ("London", "LHR", "Europe/London"),
    "Paris": ("Paris", "CDG", "Europe/Paris"),
    "Barcelona": ("Barcelona", "BCN", "Europe/Madrid"),
    "Reykjavik": ("Reykjavik", "KEF", "Atlantic/Reykjavik"),
    "Iceland": ("Iceland", "KEF", "Atlantic/Reykjavik"),
    "KEF": ("Reykjavik", "KEF", "Atlantic/Reykjavik"),
    "Orlando": ("Orlando", "MCO", "America/New_York"),
    "Maui": ("Maui", "OGG", "Pacific/Honolulu"),
    "Hawaii": ("Hawaii", "HNL", "Pacific/Honolulu"),
    "Los Angeles": ("Los Angeles", "LAX", "America/Los_Angeles"),
    "LAX": ("Los Angeles", "LAX", "America/Los_Angeles"),
    "New York": ("New York", "JFK", "America/New_York"),
    "JFK": ("New York", "JFK", "America/New_York"),
    "Singapore": ("Singapore", "SIN", "Asia/Singapore"),
    "SIN": ("Singapore", "SIN", "Asia/Singapore"),
    "Sydney": ("Sydney", "SYD", "Australia/Sydney"),
    "Seoul": ("Seoul", "ICN", "Asia/Seoul"),
    "Seoul": ("Seoul", "ICN", "Asia/Seoul"),
    "Rome": ("Rome", "FCO", "Europe/Rome"),
    "FCO": ("Rome", "FCO", "Europe/Rome"),
    "Osaka": ("Osaka", "KIX", "Asia/Tokyo"),
    "Chicago": ("Chicago", "ORD", "America/Chicago"),
    "Miami": ("Miami", "MIA", "America/New_York"),
    "Seattle": ("Seattle", "SEA", "America/Los_Angeles"),
    "Denver": ("Denver", "DEN", "America/Denver"),
    "Dallas": ("Dallas", "DFW", "America/Chicago"),
    "Salt Lake City": ("Salt Lake City", "SLC", "America/Denver"),
    "Bali": ("Bali", "DPS", "Asia/Makassar"),
    "Florence": ("Florence", "FLR", "Europe/Rome"),
    "Kyoto": ("Kyoto", "KIX", "Asia/Tokyo"),
    "Tuscany": ("Tuscany", "FLR", "Europe/Rome"),
    "Santorini": ("Santorini", "JTR", "Europe/Athens"),
    "Lisbon": ("Lisbon", "LIS", "Europe/Lisbon"),
    "Queenstown": ("Queenstown", "ZQN", "Pacific/Auckland"),
    "New Zealand": ("New Zealand", "AKL", "Pacific/Auckland"),
    "Shanghai": ("Shanghai", "PVG", "Asia/Shanghai"),
    "Beijing": ("Beijing", "PEK", "Asia/Shanghai"),
    "Taipei": ("Taipei", "TPE", "Asia/Taipei"),
    "Washington": ("Washington", "IAD", "America/New_York"),
    "Portland": ("Portland", "PDX", "America/Los_Angeles"),
}


def city_info(name: str | None) -> tuple[str, str, str]:
    if not name:
        return ("Tokyo", "HND", "Asia/Tokyo")
    key = name.strip()
    if key in AIRPORTS:
        return AIRPORTS[key]
    for k, v in AIRPORTS.items():
        if k.lower() == key.lower():
            return v
    # deterministic pseudo code for unknown cities
    code = "".join(ch for ch in key.upper() if ch.isalpha())[:3].ljust(3, "X")
    return (key, code, "UTC")
