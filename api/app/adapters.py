from __future__ import annotations
import hashlib, json, random
from typing import Any
import httpx
from .config import get_settings


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256(json.dumps([str(p) for p in parts], ensure_ascii=False).encode()).hexdigest()[:12], 16)


def _rng(*parts: Any) -> random.Random:
    return random.Random(_seed(*parts))


CARRIERS = [("UA", "United"), ("DL", "Delta"), ("AA", "American"), ("NH", "ANA"), ("BA", "British Airways")]
ROOM_TYPES = ["Standard Double", "Deluxe King", "Family Suite", "Twin Room"]
ACTIVITIES = {
    "tokyo": ["Tsukiji Food Tour", "Shibuya Walking Tour", "Meiji Shrine Visit", "Sumo Experience", "Tokyo Bay Cruise"],
    "iceland": ["Golden Circle Tour", "Blue Lagoon Entry", "Glacier Hike", "Northern Lights Chase", "South Coast Waterfalls"],
    "orlando": ["Theme Park Day Pass", "Airboat Adventure", "Kennedy Space Center", "Food Tasting Tour", "Wildlife Safari"],
    "paris": ["Louvre Museum Ticket", "Seine River Cruise", "Montmartre Food Tour", "Eiffel Tower Access", "Versailles Day Trip"],
    "rome": ["Colosseum Guided Tour", "Vatican Museums Entry", "Trastevere Food Tour", "Pantheon Walk", "Tuscany Day Trip"],
    "london": ["Tower of London", "Westminster Walking Tour", "Thames River Cruise", "British Museum Tour", "Afternoon Tea"],
    "singapore": ["Hawker Food Tour", "Gardens by the Bay", "Sentosa Island Day", "Marina Bay Cruise", "Night Safari"],
    "barcelona": ["Sagrada Familia Entry", "Gothic Quarter Tour", "Tapas Experience", "Park Guell Ticket", "Cooking Class"],
}


class MockExpediaAdapter:
    mode = "mock"
    def search_flights(self, q: dict) -> dict:
        o, d, date = q["origin"], q["destination"], q["depart_date"]
        ret = q.get("return_date") or date
        rng = _rng("fl", o, d, date, ret, q.get("adults"), q.get("cabin"))
        base = 320 + rng.randint(0, 12) * 20
        base += {"HND": 380, "NRT": 380, "TYO": 380, "LHR": 300, "CDG": 300, "SYD": 520, "KEF": 180}.get(d, 0)
        items = []
        for i in range(4):
            carrier, cname = CARRIERS[(i + rng.randint(0, 4)) % len(CARRIERS)]
            stops = 0 if i < 2 else 1
            dur = 620 + (0 if stops == 0 else rng.randint(90, 180)) + rng.randint(0, 40)
            price = base * (1.0 + i * 0.13 + (0.35 if stops else 0.0)) * (1 if q.get("trip_type") == "one_way" else 1.75)
            items.append({"id": f"fl_{_seed(o, d, date, i) % 10**8:08d}", "carrier": carrier, "carrier_name": cname,
                "flight_number": f"{carrier}{rng.randint(100, 999)}", "origin": o, "destination": d,
                "depart_time": f"{date}T{8+i*3:02d}:20:00+00:00", "arrive_time": f"{date}T{20+i:02d}:10:00+00:00",
                "duration_minutes": dur, "stops": stops, "base_price_usd": round(price, 2),
                "return_depart_time": f"{ret}T17:00:00+00:00" if q.get("trip_type") == "round_trip" else None, "badges": []})
        items.sort(key=lambda x: x["base_price_usd"])
        items[0]["badges"].append("Cheapest"); items[0]["badges"].append("Best value")
        nonstop = [i for i in items if i["stops"] == 0]
        if nonstop: nonstop[0]["badges"].append("Nonstop")
        return {"flights": items, "query": q, "source": "mock"}

    def search_hotels(self, q: dict) -> dict:
        city, area = q["destination"], q.get("area") or "city center"
        rng = _rng("ht", city, area, q.get("check_in"), q.get("check_out"), q.get("min_stars"))
        names = [f"Hotel Gracery {city}", f"The Park {city}", f"Grand Central {city}", f"Harbor View {city}"]
        base = 120 + rng.randint(0, 10) * 18
        items = []
        for i in range(4):
            stars = max(q.get("min_stars") or 3, 4 if i == 0 else 3 + (i % 2))
            items.append({"id": f"ht_{_seed(city, area, i) % 10**8:08d}", "name": names[i], "stars": min(5, stars),
                "guest_rating": round(7.8 + rng.random() * 1.8, 1), "reviews": 400 + rng.randint(0, 3000),
                "area": str(area).title(), "address": f"{10+i*12} {str(area).title()}, {city}",
                "lat": round(35.6 + rng.random() / 10, 4), "lng": round(139.7 + rng.random() / 10, 4),
                "room_type": ROOM_TYPES[i % len(ROOM_TYPES)],
                "price_per_night_usd": round(base * (1.0 + i * 0.22) * (1 + 0.15 * (stars - 3)), 2),
                "free_cancellation": i % 2 == 0,
                "amenities": ["wifi", "breakfast_available"] + (["pool"] if i == 1 else []) + (["spa"] if i == 0 else []),
                "badges": ["Best value"] if i == 0 else []})
        items.sort(key=lambda x: x["price_per_night_usd"])
        items[0]["badges"] = ["Best value"]
        return {"hotels": items, "query": q, "source": "mock"}

    def search_activities(self, q: dict) -> dict:
        city = q["destination"].lower()
        titles = ACTIVITIES.get(city, [f"{q['destination']} City Walking Tour", f"{q['destination']} Food Tasting",
            f"{q['destination']} Highlights Tour", f"{q['destination']} Sunset Cruise", f"{q['destination']} Day Trip"])
        rng = _rng("ac", city, q.get("start_date"), q.get("end_date"), q.get("interests"))
        items = []
        for i, title in enumerate(titles[:5]):
            if q.get("kid_friendly") and i == 4: title += " (Family Friendly)"
            items.append({"id": f"ac_{_seed(city, i) % 10**8:08d}", "title": title,
                "category": "food" if any(w in title for w in ("Food", "Tasting", "Hawker")) else "tour",
                "duration_minutes": [180, 120, 90, 150, 240][i % 5], "price_usd": round(45 + i * 25 + rng.randint(0, 20), 2),
                "rating": round(4.4 + rng.random() * 0.5, 1), "reviews": 150 + rng.randint(0, 1200),
                "location_label": title.split(" ")[0], "free_cancellation": i % 2 == 0,
                "available_dates": [q.get("start_date") or "2025-06-15"]})
        return {"activities": items, "query": q, "source": "mock"}

    def search_cars(self, q: dict) -> dict:
        location = q.get("pickup_location") or "Airport"
        rng = _rng("car", location, q.get("pickup_datetime"), q.get("car_class"), q.get("driver_age"))
        vendors = ["Hertz", "Avis", "Enterprise", "Sixt"]
        classes = ["economy", "compact", "midsize", "fullsize", "suv", "minivan", "luxury", "convertible"]
        models = {"compact": "Toyota Yaris", "midsize": "Toyota Camry", "suv": "Toyota RAV4 or similar",
                  "minivan": "Chrysler Pacifica", "convertible": "Ford Mustang Convertible", "economy": "Kia Rio",
                  "fullsize": "Chevrolet Malibu", "luxury": "Mercedes E-Class"}
        seats = {"compact": 4, "midsize": 5, "suv": 5, "minivan": 7, "convertible": 4, "economy": 4, "fullsize": 5, "luxury": 5}
        wanted = q.get("car_class")
        chosen = [wanted] if wanted in classes else ["economy", "midsize", "suv", "convertible"]
        base = 55 + rng.randint(0, 25)
        items = []
        for i, cls in enumerate(chosen[:4]):
            daily = base * (1 + i * 0.28) * (1.5 if cls == "suv" else 1.25 if cls in ("minivan", "luxury") else 1.0)
            items.append({"id": f"car_{_seed(location, cls, i) % 10**8:08d}", "vendor": vendors[i % 4], "car_class": cls,
                "model": models.get(cls, "Standard Car"), "seats": seats.get(cls, 5), "bags": 2 + i % 3,
                "transmission": "manual" if q.get("transmission") == "manual" else "automatic",
                "price_per_day_usd": round(daily, 2), "unlimited_mileage": True, "free_cancellation": i % 2 == 0,
                "min_driver_age": 21})
        return {"cars": items, "query": q, "source": "mock"}


class LiveExpediaAdapter:
    mode = "live"
    def __init__(self, base_url: str, api_key: str, fallback: MockExpediaAdapter | None = None):
        self.base_url = base_url.rstrip("/"); self.api_key = api_key; self.fallback = fallback
    def _call(self, endpoint: str, payload: dict) -> dict:
        last = None
        for _ in range(2):
            try:
                r = httpx.post(f"{self.base_url}/expedia/{endpoint}", json=payload, headers={"key": self.api_key}, timeout=15.0)
                if r.status_code >= 500: last = RuntimeError(f"HTTP {r.status_code}"); continue
                r.raise_for_status(); data = r.json(); data["source"] = "live"; return data
            except Exception as e:  # noqa: BLE001
                last = e
        if self.fallback is not None:
            out = getattr(self.fallback, f"search_{endpoint}")(payload["query"])
            out["source"] = "mock_fallback"; return out
        raise RuntimeError(f"Expedia live call failed: {last}")
    def search_flights(self, q): return self._call("flights", {"query": q})
    def search_hotels(self, q): return self._call("hotels", {"query": q})
    def search_activities(self, q): return self._call("activities", {"query": q})
    def search_cars(self, q): return self._call("cars", {"query": q})


def build_expedia_adapter():
    s = get_settings()
    if s.effective_expedia_mode == "live":
        return LiveExpediaAdapter(s.expedia_mcp_base_url, s.expedia_api_key or "",
                                  fallback=MockExpediaAdapter() if s.expedia_fallback_to_mock else None)
    return MockExpediaAdapter()


def normalize_flights(raw: dict, date: str, ret: str | None, travelers: int, cabin: str) -> list[dict]:
    out = []
    for it in raw.get("flights", [])[:5]:
        total = round(it["base_price_usd"] * travelers, 2)
        leg = {"direction": "outbound", "origin": it["origin"], "destination": it["destination"],
               "departure": it["depart_time"], "arrival": it["arrive_time"], "duration_minutes": it["duration_minutes"],
               "stops": it["stops"], "segments": [{"carrier": it["carrier"], "carrier_name": it["carrier_name"],
               "flight_number": it["flight_number"], "origin": it["origin"], "destination": it["destination"],
               "departure": it["depart_time"], "arrival": it["arrive_time"], "aircraft": "B789"}]}
        legs = [leg]
        if it.get("return_depart_time"):
            rt = it["return_depart_time"]
            legs.append({"direction": "return", "origin": it["destination"], "destination": it["origin"],
                "departure": rt, "arrival": f"{ret or date}T10:30:00+00:00", "duration_minutes": it["duration_minutes"],
                "stops": it["stops"], "segments": [{"carrier": it["carrier"], "carrier_name": it["carrier_name"],
                "flight_number": it["flight_number"], "origin": it["destination"], "destination": it["origin"],
                "departure": rt, "arrival": f"{ret or date}T10:30:00+00:00", "aircraft": "B789"}]})
        out.append({"option_id": it["id"], "trip_type": "round_trip" if len(legs) == 2 else "one_way",
            "total_price": {"amount": total, "currency": "USD"},
            "price_per_traveler": {"amount": round(total / max(1, travelers), 2), "currency": "USD"},
            "cabin": cabin, "refundable": False, "seats_left": 4, "legs": legs,
            "badges": it.get("badges", []), "deeplink": f"https://www.expedia.com/flights/{it['id']}"})
    return out


def normalize_hotels(raw: dict, nights: int, rooms: int) -> list[dict]:
    out = []
    for it in raw.get("hotels", [])[:5]:
        nights = max(1, nights)
        out.append({"option_id": it["id"], "name": it["name"], "star_rating": it["stars"],
            "guest_rating": it["guest_rating"], "review_count": it["reviews"], "area": it["area"], "address": it["address"],
            "lat": it.get("lat"), "lng": it.get("lng"), "image_url": f"https://picsum.photos/seed/{it['id']}/400/240",
            "room_type": it["room_type"], "price_per_night": {"amount": it["price_per_night_usd"], "currency": "USD"},
            "total_price": {"amount": round(it["price_per_night_usd"] * nights * rooms, 2), "currency": "USD"},
            "nights": nights, "free_cancellation": it["free_cancellation"], "amenities": it["amenities"],
            "deeplink": f"https://www.expedia.com/hotels/{it['id']}", "badges": it.get("badges", [])})
    return out


def normalize_activities(raw: dict) -> list[dict]:
    return [{"option_id": it["id"], "title": it["title"], "category": it["category"],
        "duration_minutes": it["duration_minutes"], "price": {"amount": it["price_usd"], "currency": "USD"},
        "rating": it["rating"], "review_count": it["reviews"], "image_url": f"https://picsum.photos/seed/{it['id']}/400/240",
        "location_label": it["location_label"], "free_cancellation": it["free_cancellation"],
        "available_dates": it["available_dates"], "deeplink": f"https://www.expedia.com/activities/{it['id']}"}
        for it in raw.get("activities", [])[:6]]


def normalize_cars(raw: dict, pickup: dict, dropoff: dict, days: int, driver_age: int | None) -> list[dict]:
    out = []
    for it in raw.get("cars", [])[:5]:
        daily = it["price_per_day_usd"]
        young = driver_age is not None and 21 <= driver_age <= 24
        if young: daily += 25
        out.append({"option_id": it["id"], "vendor": it["vendor"], "car_class": it["car_class"],
            "model_example": it["model"], "seats": it["seats"], "bags": it["bags"], "transmission": it["transmission"],
            "fuel_policy": "full_to_full", "pickup": pickup, "dropoff": dropoff,
            "total_price": {"amount": round(daily * max(1, days), 2), "currency": "USD"},
            "price_per_day": {"amount": daily, "currency": "USD"}, "unlimited_mileage": it["unlimited_mileage"],
            "free_cancellation": it["free_cancellation"], "min_driver_age": it["min_driver_age"],
            "young_driver_fee": {"amount": 25, "currency": "USD"} if young else None,
            "deeplink": f"https://www.expedia.com/cars/{it['id']}"})
    return out


class TransferMockService:
    def quote(self, query: dict) -> list[dict]:
        pax = int(query.get("passengers") or 1); bags = int(query.get("luggage_count") or pax)
        rng = _rng("tr", query.get("airport"), query.get("address"), query.get("datetime"), pax)
        vehicle = query.get("vehicle_type")
        if vehicle not in ("sedan", "suv", "van", "minibus", "luxury", "shared_shuttle"):
            vehicle = "sedan" if pax <= 3 and bags <= 3 else "van" if pax <= 6 else "minibus"
        prices = {"shared_shuttle": 22, "sedan": 65, "suv": 85, "luxury": 120, "van": 95, "minibus": 140}
        price = prices[vehicle] + rng.randint(0, 22)
        maxp = {"sedan": 3, "suv": 4, "van": 6, "minibus": 12, "luxury": 4, "shared_shuttle": 12}[vehicle]
        airport = query.get("airport") or "HND"; address = query.get("address") or "City center"
        direction = query.get("direction") or "pickup"
        frm, to = {"type": "airport", "code": airport, "label": f"{airport} Airport"}, {"type": "address", "label": address}
        if direction == "dropoff": frm, to = to, frm
        return [{"option_id": f"tr_{_seed(airport, address, direction, vehicle) % 10**8:08d}", "direction": direction,
            "vehicle_type": vehicle, "max_passengers": maxp, "max_bags": max(maxp, 3), "from": frm, "to": to,
            "pickup_time": query.get("datetime") or "2025-06-15T15:30:00+00:00",
            "pickup_time_provenance": query.get("pickup_time_provenance", "inferred"),
            "flight_number": query.get("flight_number"), "duration_minutes": 30 + (abs(hash(airport + address)) % 30),
            "price": {"amount": price, "currency": "USD"}, "provider": "DemoTransfers",
            "meet_and_greet": vehicle != "shared_shuttle", "free_cancellation_hours": 24,
            "badges": ["Best value"] if vehicle == "sedan" else []}]
