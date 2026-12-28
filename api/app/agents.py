from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from .adapters import (build_expedia_adapter, TransferMockService, normalize_flights, normalize_hotels,
                       normalize_activities, normalize_cars)
from .models.context import (CATEGORIES, slot_value, get_slot, city_info, now_iso, new_id)
from .policy import evaluate_policy

RESULT_OPTIONS: dict[str, dict[str, dict]] = {}


class _Deps:
    expedia = None
    transfers = TransferMockService()

    @classmethod
    def expedia_adapter(cls):
        if cls.expedia is None:
            cls.expedia = build_expedia_adapter()
        return cls.expedia


@dataclass
class AgentResult:
    agent: str
    status: str = "ok"  # ok | empty | blocked | error | skipped
    card: dict | None = None
    facts: list[str] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)
    proposed_patches: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    source: str = "mock"
    reason: str | None = None


def _place_code(value) -> str:
    if isinstance(value, dict):
        if value.get("iata_city"): return value["iata_city"]
        name = value.get("name", "")
    else:
        name = str(value or "")
    return city_info(name)[1]


def _place_name(value) -> str:
    if isinstance(value, dict): return value.get("name", "")
    return str(value or "")


def _rev(ctx): return int(ctx.get("revision", 0))


def _card_header(category: str, ctx: dict, source: str, summary: str, **extra) -> dict:
    card = {"type": f"{category}_card" if category != "car_rental" else "car_card",
            "card_id": new_id("cd_" + category[:1]), "category": category, "status": "fresh",
            "source": source, "query_summary": summary, "generated_at": now_iso(),
            "context_revision": _rev(ctx), "options": [], "actions": ["select", "more", "refresh"], "notice": None}
    card.update(extra)
    return card


def _store(session_id: str, category: str, card: dict, options: list[dict], source: str):
    rid = new_id("res")
    cid = card["card_id"]
    RESULT_OPTIONS.setdefault(session_id, {})[category] = {
        "options": options, "result_id": rid, "source": source, "valid_from_revision": card["context_revision"], "card_id": cid}


def search_flights(ctx: dict, session_id: str, trigger: str = "explicit", limit: int = 5) -> AgentResult:
    try:
        origin_val = slot_value(ctx, "shared.origin_city")
        dest_val = slot_value(ctx, "shared.destination_city")
        start = slot_value(ctx, "shared.start_date"); end = slot_value(ctx, "shared.end_date")
        trip_type = slot_value(ctx, "flight.trip_type") or ("round_trip" if end else "one_way")
        cabin = slot_value(ctx, "flight.cabin") or "economy"
        party = slot_value(ctx, "shared.party") or {"adults": 1, "children": 0}
        travelers = int(party.get("adults", 1)) + int(party.get("children", 0))
        origin, destination = _place_code(origin_val), _place_code(dest_val)
        q = {"origin": origin, "destination": destination, "depart_date": start, "return_date": end if trip_type != "one_way" else None,
             "adults": party.get("adults", 1), "children": party.get("children", 0), "cabin": cabin, "trip_type": trip_type,
             "nonstop_only": bool(slot_value(ctx, "flight.nonstop_only"))}
        raw = _Deps.expedia_adapter().search_flights(q)
        opts = normalize_flights(raw, start, end, travelers, cabin)
        if q.get("nonstop_only"):
            opts = [o for o in opts if all(l["stops"] == 0 for l in o["legs"])]
        opts = opts[:limit]
        source = raw.get("source", "mock")
        card = _card_header("flight", ctx, source,
            f"{origin} → {destination} · {start}–{end or ''} · {travelers} traveler(s) · {cabin}")
        card["options"] = opts
        if not opts:
            return AgentResult("flight", "empty", None, ["No flights matched your filters."], source=source)
        _store(session_id, "flight", card, opts, source)
        facts = [f"Found {len(opts)} flight options for {origin} to {destination}.",
                 f"Cheapest option total ${opts[0]['total_price']['amount']:.0f}."]
        return AgentResult("flight", "ok", card, facts, source=source)
    except Exception as e:  # noqa: BLE001
        return AgentResult("flight", "error", None, [], errors=[str(e)], source="mock")


def _hotel_dates(ctx: dict):
    ci = slot_value(ctx, "hotel.check_in") or slot_value(ctx, "shared.start_date")
    co = slot_value(ctx, "hotel.check_out") or slot_value(ctx, "shared.end_date")
    nights = 1
    try:
        if ci and co: nights = max(1, (datetime.fromisoformat(co) - datetime.fromisoformat(ci)).days)
    except Exception: nights = 1
    return ci, co, nights


def search_hotels(ctx: dict, session_id: str, trigger: str = "explicit", limit: int = 5) -> AgentResult:
    try:
        city = _place_name(slot_value(ctx, "hotel.city") or slot_value(ctx, "shared.destination_city"))
        ci, co, nights = _hotel_dates(ctx)
        area = slot_value(ctx, "hotel.area") or "city center"
        party = slot_value(ctx, "shared.party") or {"adults": 1, "children": 0}
        rooms = int(slot_value(ctx, "hotel.room_count") or 1)
        q = {"destination": city, "area": area, "check_in": ci, "check_out": co,
             "adults": party.get("adults", 1), "children": party.get("children", 0), "rooms": rooms,
             "min_stars": slot_value(ctx, "hotel.star_rating_min"), "amenities": slot_value(ctx, "hotel.amenities") or []}
        raw = _Deps.expedia_adapter().search_hotels(q)
        opts = normalize_hotels(raw, nights, rooms)
        opts = opts[:limit]
        source = raw.get("source", "mock")
        card = _card_header("hotel", ctx, source, f"{city} · {area} · {ci}–{co} · {nights} night(s) · {rooms} room(s)")
        card["options"] = opts
        if not opts:
            return AgentResult("hotel", "empty", None, ["No hotels matched your filters."], source=source)
        _store(session_id, "hotel", card, opts, source)
        facts = [f"Found {len(opts)} hotels in {city} ({area}).",
                 f"Top pick {opts[0]['name']} at ${opts[0]['price_per_night']['amount']:.0f}/night."]
        return AgentResult("hotel", "ok", card, facts, source=source)
    except Exception as e:  # noqa: BLE001
        return AgentResult("hotel", "error", None, [], errors=[str(e)], source="mock")


def quote_transfers(ctx: dict, session_id: str, trigger: str = "explicit") -> AgentResult:
    try:
        dest = _place_name(slot_value(ctx, "shared.destination_city"))
        airport = slot_value(ctx, "transfer.airport")
        if not airport and dest:
            airport = city_info(dest)[1]
        direction = slot_value(ctx, "transfer.direction") or "pickup"
        address = slot_value(ctx, "transfer.address") or slot_value(ctx, "hotel.area") or f"Central {dest}"
        dt = slot_value(ctx, "transfer.pickup_time")
        if not dt:
            start = slot_value(ctx, "shared.start_date")
            dt = f"{start}T14:45:00+00:00" if start else None
        q = {"direction": direction, "airport": airport, "address": address, "datetime": dt,
             "passengers": slot_value(ctx, "transfer.passengers"),
             "luggage_count": slot_value(ctx, "transfer.luggage_count"),
             "vehicle_type": slot_value(ctx, "transfer.vehicle_type"),
             "pickup_time_provenance": (get_slot(ctx, "transfer.pickup_time") or {}).get("provenance", "inferred"),
             "flight_number": slot_value(ctx, "transfer.flight_number")}
        opts = _Deps.transfers.quote(q)
        card = _card_header("transfer", ctx, "mock", f"{direction.title()} · {airport} · {address}")
        card["options"] = opts
        _store(session_id, "transfer", card, opts, "mock")
        return AgentResult("transfer", "ok", card, [f"Transfer quote: {opts[0]['vehicle_type']} at ${opts[0]['price']['amount']:.0f}."], source="mock")
    except Exception as e:  # noqa: BLE001
        return AgentResult("transfer", "error", None, [], errors=[str(e)], source="mock")


def search_cars(ctx: dict, session_id: str, trigger: str = "explicit", limit: int = 5) -> AgentResult:
    try:
        dest = _place_name(slot_value(ctx, "shared.destination_city"))
        code = city_info(dest)[1]
        age = slot_value(ctx, "car_rental.driver_age")
        if slot_value(ctx, "car_rental.drives") is False or slot_value(ctx, "car_rental.has_license") is False:
            return AgentResult("car_rental", "blocked", None, ["You told me you are not driving, so I won't suggest a rental car."], source="mock")
        if age is not None and age < 21:
            return AgentResult("car_rental", "blocked", None,
                ["Drivers must be at least 21 to rent a car. A private transfer is a good alternative."],
                suggestions=[{"label": "Book a transfer", "action": {"type": "quick_reply", "text": "Book an airport transfer"}}], source="mock")
        pickup_loc = slot_value(ctx, "car_rental.pickup_location")
        pickup_dt = slot_value(ctx, "car_rental.pickup_datetime") or f"{slot_value(ctx, 'shared.start_date')}T15:00:00+00:00"
        dropoff_dt = slot_value(ctx, "car_rental.dropoff_datetime") or f"{slot_value(ctx, 'shared.end_date')}T14:00:00+00:00"
        days = 1
        try: days = max(1, (datetime.fromisoformat(dropoff_dt[:10]) - datetime.fromisoformat(pickup_dt[:10])).days)
        except Exception: pass
        q = {"pickup_location": code, "pickup_datetime": pickup_dt, "dropoff_location": code,
             "dropoff_datetime": dropoff_dt, "driver_age": age,
             "car_class": slot_value(ctx, "car_rental.car_class"),
             "transmission": slot_value(ctx, "car_rental.transmission") or "any"}
        raw = _Deps.expedia_adapter().search_cars(q)
        pickup = {"location": code, "label": f"{dest} Airport" if not pickup_loc else (pickup_loc.get("label") if isinstance(pickup_loc, dict) else str(pickup_loc)), "datetime": pickup_dt}
        dropoff = {"location": code, "label": f"{dest} Airport" if not pickup_loc else pickup["label"], "datetime": dropoff_dt}
        opts = normalize_cars(raw, pickup, dropoff, days, age)[:limit]
        source = raw.get("source", "mock")
        card = _card_header("car_rental", ctx, source, f"{dest} · {pickup_dt[:10]}–{dropoff_dt[:10]} · {days} day(s)")
        card["type"] = "car_card"
        card["options"] = opts
        policy = evaluate_policy(ctx, {"car_rental"} if trigger == "explicit" else {"itinerary", "flight"})
        if trigger != "explicit":
            card["notice"] = policy.get("note") or "Suggested for your trip."
        if not opts:
            return AgentResult("car_rental", "empty", None, ["No rental cars available."], source=source)
        _store(session_id, "car_rental", card, opts, source)
        return AgentResult("car_rental", "ok", card, [f"Found {len(opts)} rental cars from ${opts[0]['total_price']['amount']:.0f}."], source=source)
    except Exception as e:  # noqa: BLE001
        return AgentResult("car_rental", "error", None, [], errors=[str(e)], source="mock")


def search_activities(ctx: dict, session_id: str, trigger: str = "explicit", limit: int = 6) -> AgentResult:
    try:
        dest = _place_name(slot_value(ctx, "shared.destination_city"))
        q = {"destination": dest, "start_date": slot_value(ctx, "shared.start_date"),
             "end_date": slot_value(ctx, "shared.end_date"), "interests": slot_value(ctx, "activities.interests") or [],
             "kid_friendly": bool(slot_value(ctx, "activities.kid_friendly"))}
        raw = _Deps.expedia_adapter().search_activities(q)
        opts = normalize_activities(raw)[:limit]
        source = raw.get("source", "mock")
        card = _card_header("activities", ctx, source, f"{dest} · top experiences")
        card["type"] = "activity_card"
        card["options"] = opts
        if not opts:
            return AgentResult("activities", "empty", None, ["No activities found."], source=source)
        _store(session_id, "activities", card, opts, source)
        return AgentResult("activities", "ok", card, [f"Found {len(opts)} things to do in {dest}."], source=source)
    except Exception as e:  # noqa: BLE001
        return AgentResult("activities", "error", None, [], errors=[str(e)], source="mock")


def build_itinerary(ctx: dict, session_id: str, trigger: str = "explicit") -> AgentResult:
    try:
        dest = _place_name(slot_value(ctx, "shared.destination_city"))
        start = slot_value(ctx, "shared.start_date"); end = slot_value(ctx, "shared.end_date")
        if not start or not end:
            return AgentResult("itinerary", "blocked", None, ["I need your travel dates to build a day-by-day plan."], source="mock")
        d0, d1 = datetime.fromisoformat(start), datetime.fromisoformat(end)
        day_count = max(1, min(14, (d1 - d0).days + 1))
        pace = slot_value(ctx, "itinerary.pace") or slot_value(ctx, "activities.pace") or "moderate"
        sel = ctx.get("selections") or {}
        flight_sel = sel.get("flight"); hotel_sel = sel.get("hotel")
        transfer_sels = sel.get("transfer") or []
        activity_sels = sel.get("activities") or []
        activity_opts = list((RESULT_OPTIONS.get(session_id, {}).get("activities") or {}).get("options", []))
        selected_activities = [a for a in activity_opts if any(s.get("option_id") == a["option_id"] for s in activity_sels if s)] or activity_opts
        days = []
        acts_per_day = {"relaxed": 1, "moderate": 2, "packed": 3}.get(pace, 2)
        act_idx = 0
        for i in range(day_count):
            day_date = (d0 + timedelta(days=i)).date().isoformat()
            items = []
            if i == 0:
                items.append({"time": "14:45", "kind": "flight", "ref_option_id": (flight_sel or {}).get("option_id") or None,
                              "label": f"Arrive in {dest}" + (f" ({flight_sel.get('summary')})" if flight_sel else "")})
                if transfer_sels:
                    items.append({"time": "15:30", "kind": "transfer", "ref_option_id": transfer_sels[0].get("option_id"),
                                  "label": "Private transfer to hotel"})
                if hotel_sel:
                    items.append({"time": "16:30", "kind": "hotel_checkin", "ref_option_id": hotel_sel.get("option_id"),
                                  "label": f"Check in at {hotel_sel.get('summary') or 'your hotel'}"})
            if i == day_count - 1 and hotel_sel:
                items.append({"time": "11:00", "kind": "hotel_checkout", "ref_option_id": hotel_sel.get("option_id"),
                              "label": "Check out of hotel"})
            for _ in range(acts_per_day):
                if act_idx < len(selected_activities):
                    a = selected_activities[act_idx]; act_idx += 1
                    items.append({"time": "10:00" if len(items) == 0 else "14:00", "kind": "activity",
                                  "ref_option_id": a["option_id"], "label": a["title"]})
            if len(items) < 3:
                items.append({"time": "19:00", "kind": "free", "ref_option_id": None,
                              "label": f"Free time: explore {dest} at your own pace"})
            days.append({"date": day_date, "title": "Arrival & settling in" if i == 0 else f"Day {i+1} in {dest}", "items": sorted(items, key=lambda x: x["time"])})
        card = {"type": "itinerary_card", "card_id": new_id("cd_i"), "category": "itinerary", "status": "fresh",
                "source": "mock", "query_summary": f"{dest} · {day_count} days · {pace} pace",
                "generated_at": now_iso(), "context_revision": _rev(ctx), "days": days,
                "actions": ["regenerate", "adjust_pace"]}
        return AgentResult("itinerary", "ok", card, [f"Built a {day_count}-day {pace} itinerary for {dest}."], source="mock")
    except Exception as e:  # noqa: BLE001
        return AgentResult("itinerary", "error", None, [], errors=[str(e)], source="mock")


def get_options(session_id: str, category: str) -> list[dict]:
    entry = (RESULT_OPTIONS.get(session_id) or {}).get(category) or {}
    return entry.get("options", [])
