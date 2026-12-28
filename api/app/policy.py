from __future__ import annotations
import math
from datetime import datetime, timedelta, timezone
from .models.context import (CATEGORIES, get_slot, set_slot, del_slot, slot_value, make_slot,
                             city_info, now_iso)

PLANNING_INTENTS = {"flight", "hotel", "transfer", "car_rental", "itinerary", "activities"}
SEARCH_INTENTS = {"flight", "hotel", "transfer", "car_rental", "activities", "itinerary"}
TRANSIT_RICH = ["tokyo", "osaka", "kyoto", "seoul", "singapore", "hong kong", "london", "paris",
                "new york", "berlin", "amsterdam", "vienna", "zurich", "taipei", "shanghai", "beijing"]
CAR_FRIENDLY = ["iceland", "new zealand", "yellowstone", "grand canyon", "zion", "yosemite", "maui",
                "kauai", "big island", "hawaii", "scottish highlands", "tuscany", "provence", "algarve",
                "tasmania", "crete", "sardinia", "sicily", "mallorca", "costa rica", "namibia", "norway",
                "banff", "jasper", "puerto rico", "utah", "salt lake city", "queenstown"]

DEPENDENCIES = {
    "shared.origin_city": ["flight"],
    "shared.destination_city": ["flight", "hotel", "transfer", "car_rental", "activities", "itinerary"],
    "shared.start_date": ["flight", "hotel", "transfer", "car_rental", "itinerary"],
    "shared.end_date": ["flight", "hotel", "car_rental", "itinerary"],
    "shared.party": ["flight", "hotel", "transfer", "car_rental", "activities", "itinerary"],
    "shared.budget": ["flight", "hotel", "car_rental", "activities"],
    "shared.trip_style": ["car_rental", "itinerary"],
    "flight.trip_type": ["flight"], "flight.cabin": ["flight"], "flight.nonstop_only": ["flight"],
    "flight.preferred_airlines": ["flight"], "flight.departure_time_pref": ["flight"],
    "flight.origin_airport": ["flight"], "flight.destination_airport": ["flight"],
    "hotel.city": ["hotel", "transfer"], "hotel.check_in": ["hotel"], "hotel.check_out": ["hotel"],
    "hotel.area": ["hotel", "transfer"], "hotel.room_type": ["hotel"], "hotel.room_count": ["hotel"],
    "hotel.star_rating_min": ["hotel"], "hotel.amenities": ["hotel"],
    "transfer.direction": ["transfer"], "transfer.flight_number": ["transfer"], "transfer.airport": ["transfer"],
    "transfer.address": ["transfer"], "transfer.pickup_time": ["transfer"], "transfer.vehicle_type": ["transfer"],
    "transfer.passengers": ["transfer"], "transfer.luggage_count": ["transfer"],
    "car_rental.drives": ["car_rental"], "car_rental.has_license": ["car_rental"],
    "car_rental.driver_age": ["car_rental"], "car_rental.car_class": ["car_rental"],
    "car_rental.transmission": ["car_rental"], "car_rental.pickup_location": ["car_rental"],
    "car_rental.pickup_datetime": ["car_rental"], "car_rental.dropoff_location": ["car_rental"],
    "car_rental.dropoff_datetime": ["car_rental"],
    "activities.interests": ["activities"], "activities.pace": ["activities"],
    "activities.dates": ["activities"], "activities.kid_friendly": ["activities"],
    "itinerary.pace": ["itinerary"], "itinerary.must_see": ["itinerary"], "itinerary.day_count": ["itinerary"],
}


def _parse_dt(date_str: str | None, fallback_hour: int = 14) -> datetime | None:
    if not date_str:
        return None
    try:
        if "T" in date_str:
            s = date_str.replace("Z", "+00:00")
            return datetime.fromisoformat(s)
        d = datetime.fromisoformat(date_str[:10])
        return d.replace(hour=fallback_hour, tzinfo=timezone.utc)
    except Exception:
        return None


def _fmt_dt(dt: datetime) -> str:
    return dt.isoformat()


def _arrival_dt(ctx: dict) -> datetime | None:
    sel = (ctx.get("selections") or {}).get("flight")
    if sel and sel.get("status") == "selected" and sel.get("key_times", {}).get("outbound_arrival"):
        arr = sel["key_times"]["outbound_arrival"]
        st = slot_value(ctx, "shared.start_date")
        if not st or arr[:10] == st:
            return _parse_dt(arr)
    return _parse_dt(slot_value(ctx, "shared.start_date"), 14)


def _return_dt(ctx: dict) -> datetime | None:
    sel = (ctx.get("selections") or {}).get("flight")
    if sel and sel.get("status") == "selected" and sel.get("key_times", {}).get("return_departure"):
        retd = sel["key_times"]["return_departure"]
        en = slot_value(ctx, "shared.end_date")
        if not en or retd[:10] == en:
            return _parse_dt(retd)
    return _parse_dt(slot_value(ctx, "shared.end_date"), 17)


def derive(ctx: dict, turn: int = 0) -> list[dict]:
    """Fill inferred/default slots from shared slots. Never overwrites user_stated."""
    changes: list[dict] = []
    dest = slot_value(ctx, "shared.destination_city")
    dest_name = dest.get("name") if isinstance(dest, dict) else dest
    start = slot_value(ctx, "shared.start_date")
    end = slot_value(ctx, "shared.end_date")
    party = slot_value(ctx, "shared.party") or {"adults": 1, "children": 0}
    adults = int(party.get("adults", 1))
    children = int(party.get("children", 0))
    passengers = adults + children
    lug = party.get("luggage_count")

    def put(path: str, value, provenance: str = "inferred", derived_from=None):
        if value is None:
            return
        old = get_slot(ctx, path)
        if old and old.get("provenance") == "user_stated":
            return
        if old and old.get("value") == value and old.get("provenance") == provenance:
            return
        new = make_slot(value, provenance, "derivation", confirmed=False, derived_from=derived_from)
        set_slot(ctx, path, new)
        changes.append({"path": path, "old": old, "new": new})

    dest_iata = None
    if dest_name:
        _, code, _ = city_info(dest_name)
        dest_iata = code
        put("hotel.city", {"name": dest_name, "iata_city": code}, "inferred", ["shared.destination_city"])

    arrival = _arrival_dt(ctx)
    ret = _return_dt(ctx)
    if arrival:
        put("hotel.check_in", arrival.date().isoformat(), "inferred", ["shared.start_date"])
    if ret:
        put("hotel.check_out", ret.date().isoformat(), "inferred", ["shared.end_date"])
    put("hotel.room_count", max(1, math.ceil(adults / 2)), "default", ["shared.party"])

    put("transfer.passengers", passengers, "inferred", ["shared.party"])
    put("transfer.luggage_count", lug if lug is not None else passengers, "inferred", ["shared.party"])
    if dest_iata:
        put("transfer.airport", dest_iata, "inferred", ["shared.destination_city"])
    direction = slot_value(ctx, "transfer.direction")
    if direction in (None, "pickup", "both") and arrival:
        put("transfer.pickup_time", _fmt_dt(arrival + timedelta(minutes=45)), "inferred",
            ["shared.start_date"])
    elif direction == "dropoff" and ret:
        put("transfer.pickup_time", _fmt_dt(ret - timedelta(hours=3)), "inferred", ["shared.end_date"])
    hotel_sel = (ctx.get("selections") or {}).get("hotel")
    if hotel_sel and hotel_sel.get("key_places", {}).get("hotel_address"):
        put("transfer.address", hotel_sel["key_places"]["hotel_address"], "inferred", ["selections.hotel"])
    elif slot_value(ctx, "hotel.area"):
        put("transfer.address", slot_value(ctx, "hotel.area"), "inferred", ["hotel.area"])

    if dest_iata:
        put("car_rental.pickup_location", {"type": "airport", "code": dest_iata, "label": f"{dest_name} Airport"},
            "inferred", ["shared.destination_city"])
        put("car_rental.dropoff_location", {"type": "airport", "code": dest_iata, "label": f"{dest_name} Airport"},
            "inferred", ["shared.destination_city"])
    if arrival:
        put("car_rental.pickup_datetime", _fmt_dt(arrival + timedelta(hours=1)), "inferred", ["shared.start_date"])
    if ret:
        put("car_rental.dropoff_datetime", _fmt_dt(ret - timedelta(hours=3)), "inferred", ["shared.end_date"])
    car_class = "compact" if passengers <= 2 and (lug or 2) <= 2 else "midsize" if passengers <= 4 else "suv" if passengers <= 5 else "minivan"
    put("car_rental.car_class", car_class, "default", ["shared.party"])
    put("activities.kid_friendly", children > 0, "inferred", ["shared.party"])
    return changes


def _changed_paths(old_ctx: dict, new_ctx: dict) -> list[str]:
    out = []
    for sec in ["shared", "flight", "hotel", "transfer", "car_rental", "activities", "itinerary"]:
        a, b = old_ctx.get(sec, {}), new_ctx.get(sec, {})
        for k in set(a) | set(b):
            if (a.get(k) or {}).get("value") != (b.get(k) or {}).get("value") or (a.get(k) or {}).get("provenance") != (b.get(k) or {}).get("provenance"):
                out.append(f"{sec}.{k}")
    return out


def invalidate(ctx: dict, changed_paths: list[str], reason: str) -> list[str]:
    affected: list[str] = []
    for path in changed_paths:
        for cat in DEPENDENCIES.get(path, []):
            if cat not in affected:
                affected.append(cat)
    # Selection changes propagate too
    touched: list[str] = []
    for cat in affected:
        r = ctx["results"].get(cat)
        changed = False
        if r and r.get("status") in ("fresh", "stale"):
            if r.get("status") != "stale":
                r["status"] = "stale"
                r["stale_reason"] = reason
            changed = True
        sel = (ctx.get("selections") or {}).get(cat)
        if isinstance(sel, list):
            for s in sel:
                if s and s.get("status") == "selected":
                    s["status"] = "needs_reconfirm"; changed = True
        elif isinstance(sel, dict) and sel.get("status") == "selected":
            sel["status"] = "needs_reconfirm"; changed = True
        if changed: touched.append(cat)
    return touched


def evaluate_policy(ctx: dict, intents: set[str]) -> dict:
    dest = slot_value(ctx, "shared.destination_city")
    dest_name = (dest.get("name") if isinstance(dest, dict) else dest) or ""
    extra = slot_value(ctx, "shared.extra_destinations") or []
    names = [dest_name] + [ (e.get("name") if isinstance(e, dict) else str(e)) for e in extra ]
    text = " ".join(names).lower()
    style = slot_value(ctx, "shared.trip_style")
    transit_rich = any(c in text for c in TRANSIT_RICH)
    car_friendly = any(c in text for c in CAR_FRIENDLY)
    drives = slot_value(ctx, "car_rental.drives")
    has_license = slot_value(ctx, "car_rental.has_license")
    age = slot_value(ctx, "car_rental.driver_age")
    result = {"car": "none", "trigger": "none", "suppression_reason": None, "offer_choice": False,
              "skip_pickup_transfer": False, "note": None}
    if drives is False:
        result.update(car="blocked", suppression_reason="user_declined_driving")
        return result
    if has_license is False:
        result.update(car="blocked", suppression_reason="no_license")
        return result
    if age is not None and age < 21:
        result.update(car="blocked", suppression_reason="driver_under_21")
        return result
    if "car_rental" in intents:
        result.update(car="run", trigger="explicit")
        return result
    planning = bool(intents & PLANNING_INTENTS)
    if not planning:
        return result
    if transit_rich:
        result.update(car="skip", suppression_reason="transit_rich_destination")
        return result
    start = slot_value(ctx, "shared.start_date")
    end = slot_value(ctx, "shared.end_date")
    nights = 0
    try:
        if start and end:
            nights = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
    except Exception:
        nights = 0
    party = slot_value(ctx, "shared.party") or {"adults": 1, "children": 0}
    children = int(party.get("children", 0)); lug = party.get("luggage_count") or 0
    if style in ("road_trip", "multi_city") or len(names) > 1:
        result.update(car="run", trigger="proactive_multi_city",
                      note="Suggested because this trip covers multiple destinations by road.")
        return result
    if car_friendly:
        result.update(car="run", trigger="proactive_destination",
                      note=f"Suggested because {dest_name} is best explored by car.")
        return result
    if (children > 0 or lug >= 4) and nights > 3:
        result.update(car="choice", trigger="offer_choice_family", offer_choice=True)
        return result
    return result


def required_missing(ctx: dict, intent: str) -> list[str]:
    missing: list[str] = []
    if intent == "flight":
        for p in ("shared.origin_city", "shared.destination_city", "shared.start_date"):
            if not slot_value(ctx, p):
                missing.append(p)
        trip_type = slot_value(ctx, "flight.trip_type") or "round_trip"
        if trip_type != "one_way" and not slot_value(ctx, "shared.end_date"):
            missing.append("shared.end_date")
    elif intent == "hotel":
        if not slot_value(ctx, "hotel.city") and not slot_value(ctx, "shared.destination_city"):
            missing.append("shared.destination_city")
        if not slot_value(ctx, "hotel.check_in") and not slot_value(ctx, "shared.start_date"):
            missing.append("shared.start_date")
        if not slot_value(ctx, "hotel.check_out") and not slot_value(ctx, "shared.end_date"):
            missing.append("shared.end_date")
    elif intent == "transfer":
        if not slot_value(ctx, "shared.destination_city") and not slot_value(ctx, "transfer.airport"):
            missing.append("shared.destination_city")
        if not slot_value(ctx, "shared.start_date") and not slot_value(ctx, "transfer.pickup_time"):
            missing.append("shared.start_date")
    elif intent == "car_rental":
        if not slot_value(ctx, "shared.destination_city"):
            missing.append("shared.destination_city")
        if not slot_value(ctx, "car_rental.pickup_datetime") and not slot_value(ctx, "shared.start_date"):
            missing.append("shared.start_date")
        if slot_value(ctx, "car_rental.drives") is not False and slot_value(ctx, "car_rental.has_license") is not False:
            if slot_value(ctx, "car_rental.driver_age") is None:
                missing.append("car_rental.driver_age")
    elif intent == "activities":
        if not slot_value(ctx, "shared.destination_city"):
            missing.append("shared.destination_city")
    elif intent == "itinerary":
        for p in ("shared.destination_city", "shared.start_date", "shared.end_date"):
            if not slot_value(ctx, p):
                missing.append(p)
    return missing
