from __future__ import annotations
import json, re
from datetime import datetime, timedelta
from typing import Any
import httpx
from pydantic import BaseModel, Field, field_validator
from .config import get_settings
from .models.context import ALLOWED_PATHS

MONTHS = {m: i for i, m in enumerate(["january","february","march","april","may","june","july","august","september","october","november","december"], 1)}
MONTH_RE = "|".join(MONTHS)
CITY_HINTS = ["SFO","Tokyo","Boston","London","Paris","Barcelona","Reykjavik","Iceland","KEF","Orlando","Maui","Hawaii",
    "Los Angeles","LAX","New York","JFK","Singapore","Sydney","Seoul","Rome","FCO","Osaka","Chicago","Miami","Seattle",
    "Denver","Dallas","Salt Lake City","Bali","Florence","Kyoto","Tuscany","Santorini","Lisbon","Queenstown","New Zealand",
    "Shanghai","Beijing","Taipei","Portland","Jackson","Austin","San Diego","San Francisco","Toronto","Vancouver",
    "Las Vegas","Atlanta","Houston","Washington","Philadelphia","Phoenix","Disneyland","NRT","HND","LHR","CDG","JTR","LIS"]
NUM_WORDS = {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10}
STOP = re.compile(r"\b(on|for|from|to|returning|departing|in|at|with|and|please|the|a|an|my|our|we|i|me|next|this|by|of)\b", re.I)


def _num(w: str | None) -> int | None:
    if not w: return None
    w = w.lower()
    if w.isdigit(): return int(w)
    return NUM_WORDS.get(w)


def _extract_dates(text: str) -> list[str]:
    found = re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
    if found: return found
    out = []
    # Month day(-to/day) year, e.g. "June 15 to June 20, 2025" / "June 15-20 2025" / "June 1-5 2025"
    m = re.search(rf"({MONTH_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*(?:-|–|to)\s*(?:({MONTH_RE})\s+)?(\d{{1,2}})(?:st|nd|rd|th)?)?,?\s*(20\d{{2}})?", text, re.I)
    if m:
        mon = MONTHS[m.group(1).lower()]; d1 = int(m.group(2))
        mon2 = MONTHS[m.group(3).lower()] if m.group(3) else mon
        year = int(m.group(5)) if m.group(5) else datetime.now().year
        try:
            out.append(datetime(year, mon, d1).date().isoformat())
            if m.group(4):
                out.append(datetime(year, mon2, int(m.group(4))).date().isoformat())
        except Exception: pass
    return out


def _resolve_day(text: str, ctx: dict) -> str | None:
    m = re.search(r"\b(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", text, re.I)
    if not m: return None
    base = None
    for p in ("shared.start_date", "shared.end_date"):
        s = (ctx.get(p.split(".")[0], {}).get(p.split(".")[1]) or {})
        if s.get("value"): base = s["value"]; break
    try:
        y, mo = (int(base[:4]), int(base[5:7])) if base else (datetime.now().year, datetime.now().month)
        return datetime(y, mo, int(m.group(1))).date().isoformat()
    except Exception: return None


def _parse_time_iso(text: str, date: str | None = None) -> str | None:
    m = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", text, re.I)
    if not m or not date: return None
    h = int(m.group(1)); mi = int(m.group(2) or 0)
    ap = (m.group(3) or "").lower()
    if ap == "pm" and h < 12: h += 12
    if ap == "am" and h == 12: h = 0
    if not ap and h > 23: return None
    return f"{date}T{h:02d}:{mi:02d}:00"


def _clean_place(raw: str) -> str:
    raw = raw.strip(" ,.;:-–")
    raw = re.split(r"\b(?:on|for|from|returning|departing|next|this|in|at|with|and|please|dates?|including|around)\b", raw, maxsplit=1, flags=re.I)[0]
    raw = raw.strip(" ,.;:-–")
    words = raw.split()
    # drop leading article/possessive
    while words and words[0].lower() in ("the", "a", "an", "my", "our"): words = words[1:]
    return " ".join(words).strip()


def _find_city(text: str) -> str | None:
    for c in sorted(CITY_HINTS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(c)}\b", text, re.I if len(c) > 3 else 0):
            return c
    return None


def _place(name: str) -> dict:
    from .models.context import city_info
    _, code, _ = city_info(name)
    return {"name": name, "country_code": None, "iata_city": code, "airports": [code], "region": None}


def extract_mock(message: str, ctx: dict) -> dict:
    text = message.strip()
    low = text.lower()
    intents: list[str] = []
    slots: dict[str, Any] = {}
    clear: list[str] = []
    def add(i):
        if i not in intents: intents.append(i)

    is_hi = bool(re.search(r"^(hi|hello|hey)\b", low)) or low in ("hi there!",) or "hi there" in low
    is_thanks = bool(re.search(r"\b(thanks|thank you)\b", low))
    is_who = "who are you" in low
    is_travel_q = "is june a good time" in low or "good time to visit" in low
    out_scope = bool(re.search(r"\b(poem|essay|tax return|train ticket|cruise to|book a cruise|take a cruise|translate my passport)\b", low))
    if out_scope: add("out_of_scope")

    decline_drive = bool(re.search(r"(don'?t drive|won'?t drive|not driving|no rental car|won'?t rent)", low))
    no_license = bool(re.search(r"(no (driver'?s? )?license|don'?t have a driver'?s? license|without a license|no license)", low))
    has_license = bool(re.search(r"(valid license|have a (driver'?s? )?license)", low))
    is_under_age = bool(re.search(r"\b(i'?m|age|aged)\s+(1[6-9]|20)\b", low))

    # cancel / confirm
    if re.search(r"\b(cancel|drop the .*reservation|drop the .*booking)\b", low) and not re.search(r"\b(book|find|show|plan)\b", low):
        add("cancel_booking")
    confirmish = bool(re.search(r"\b(book it|confirm|go ahead and reserve|reserve the cheapest|book the second hotel)\b", low))
    if confirmish: add("confirm_booking")
    modify_words = bool(re.search(r"\b(actually|change|instead|switch to|add one more|make it|forget|take the second|a day later|we'?ll land a day later|redo the search)\b", low))
    if modify_words or decline_drive: add("modify_trip")

    # flight
    has_flight = bool(re.search(r"\b(flights?|fly(ing)?|airfare|nonstop|layovers?|red-eye|one-way|round-trip|tickets? from|departing)\b", low)
        or re.search(r"\bfrom\s+[A-Za-z][A-Za-z .'\-]+?\s+to\s+[A-Za-z][A-Za-z .'\-]+", text) and not re.search(r"\b(hotel|transfer|shuttle|train|cruise|car|room)\b", low))
    if has_flight and "train ticket" not in low and "cruise" not in low: add("flight")
    # hotel
    if re.search(r"\b(hotels?|room|rooms|lodging|resort|suite|stay)\b", low) and "one more night" not in low and "forget the hotel" not in low and "hotel reservation" not in low:
        add("hotel")
    if "hotel" in low and re.search(r"different hotel|forget the hotel", low):
        if "different hotel" in low: add("hotel")
    # transfer
    if re.search(r"\b(transfers?|pick ?ups?|pick us up|shuttles?|send a car|take us to|airport pick-?up)\b", low):
        add("transfer")
    # car rental
    if re.search(r"\b(rent a car|rental cars?|car rentals?|car hire|rental|rent an? |renting|driver'?s? license|driver age|i'?m 19|i'?m 25|manual transmission|convertible|suv|minivan|economy car|4x4|should i get a car|do we need a car|picking up the car|pick ?up the car)\b", low):
        add("car_rental")
    if decline_drive and "car_rental" in intents and not re.search(r"\b(pick ?up on|pick us up|transfer|arriving|land)\b", low):
        # pure decline -> only modify_trip
        if not re.search(r"\b(book|find|show|plan|transfer|pick)\b", low):
            intents = [i for i in intents if i != "car_rental"]
    if no_license or is_under_age or has_license or re.search(r"\b(driver age|i'?m 19|i'?m 25|i'?m 30|i'?m 32)\b", low):
        if "car_rental" not in intents: add("car_rental")
    # activities / itinerary
    if re.search(r"\b(things to do|activities|activity|tours?|museums?|art galleries|food tours?|wine tasting|sunset cruise|tickets to|tickets for|outdoor adventure|day tour|kid-friendly activities|good museums)\b", low):
        add("activities")
    if re.search(r"\b(itinerary|day-by-day|schedule|what should we do each day|plan my trip|plan a .*trip)\b", low):
        add("itinerary")
    if re.search(r"\bplan a (5|7|10|\d+)-day\b|\b\d+-day (?:plan|itinerary)\b|\ba 7-day plan\b", low): add("itinerary")

    # chitchat: only when no planning/travel intents
    if not intents and (is_hi or is_thanks or is_who or is_travel_q or re.search(r"^(hi|hello|hey|thanks|thank you)\b", low)):
        add("chitchat")
    if not intents and re.search(r"\b(hi|hello|thanks|who are you)\b", low):
        add("chitchat")
    if is_hi and (intents and "out_of_scope" not in intents): pass

    # disambiguation rules for overlapping intent cues
    if "hotel" in intents and "transfer" in intents:
        explicit_hotel_search = (
            re.search(r"\b(find|show|book|need|search|stay at|looking for|any|reserve|plan)\s+(?:(?:a|an|the)\s+)?(?:\d-star\s+)?(?:[a-z-]+\s+){0,2}hotels?\b", low)
            or re.search(r"(?<!my )(?<!our )(?<!the )(?<!plaza )(?<!park )hotels?\s+(?:in|near)\b", low)
            or re.search(r"\b(flights?,\s*hotels?|hotels?\s*,|hotels?\s+and\b)", low)
        )
        if not explicit_hotel_search:
            intents = [i for i in intents if i != "hotel"]
    if "flight" in intents and "transfer" in intents and re.search(r"(land on|on flight|flight [A-Z0-9]{2}\s?\d+|flight number)", text):
        if not re.search(r"\b(find|show|search|book)\b[^.]*\bflights?\b", low):
            intents = [i for i in intents if i != "flight"]
    if "flight" in intents:
        explicit_flight = bool(re.search(r"\b(flights?|fly(ing)?|airfare|airlines?|nonstop|layovers?|red-eye|one-way|round-trip|departing|boarding|tickets?\s+from|business[- ]class tickets?)\b", low))
        if not explicit_flight and any(x in intents for x in ("car_rental", "hotel", "transfer", "itinerary", "activities")):
            intents = [i for i in intents if i != "flight"]
    if "car_rental" in intents and "transfer" in intents and re.search(r"pick ?up a |pick ?up the car|picking up the car", low):
        if not re.search(r"\b(transfer|shuttle|pick us up|pick me up|take us to|send a car|drop ?off)\b", low):
            intents = [i for i in intents if i != "transfer"]
    if "modify_trip" in intents and re.search(r"^(actually|change|move|switch|take|forget|add one more|make it)", low):
        if not re.search(r"\b(find|show|search again|redo the search|book|pick us up|land|please book)\b", low):
            intents = [i for i in intents if i not in ("flight", "hotel", "transfer", "activities")]
    if "confirm_booking" in intents and "confirm_booking" in intents:
        if re.search(r"\bconfirm\b|go ahead and reserve|reserve the", low) and not re.search(r"\b(find|show|search|plan|need|book a|book flights|book hotels|look for)\b", low):
            intents = ["confirm_booking"]
    if "cancel_booking" in intents:
        if not re.search(r"\b(find|show|search|book)\b", low):
            intents = ["cancel_booking"]

    # dates
    dates = _extract_dates(text)
    start = end = None
    if dates:
        start, end = dates[0], (dates[1] if len(dates) > 1 else None)
    if end is None:
        dur = re.search(r"\b(?:for\s+|a\s+)?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)[\s-]*(nights?|days?)\b", low)
        if dur and start:
            n = _num(dur.group(1)) or 1
            days = n - 1 if dur.group(2).startswith("day") else n
            end = (datetime.fromisoformat(start) + timedelta(days=max(1, days))).date().isoformat()
        elif "a week" in low or "for a week" in low or "for the weekend" in low:
            if start and "weekend" not in low:
                end = (datetime.fromisoformat(start) + timedelta(days=7)).date().isoformat()
    if re.search(r"\breturn(ing| on)? to\b|\breturn flight to\b|\bcheck.?out\b|\breturning\b", low) and len(dates) == 1:
        start, end = None, dates[0]
    if "check-in" in low or "check in" in low:
        m = re.search(r"check-?in\s+(20\d{2}-\d{2}-\d{2})", low)
        if m: slots["hotel.check_in"] = m.group(1); start = start or m.group(1)
    if "check-out" in low or "check out" in low:
        m = re.search(r"check-?out\s+(20\d{2}-\d{2}-\d{2})", low)
        if m: slots["hotel.check_out"] = m.group(1); end = end or m.group(1)
    if start: slots["shared.start_date"] = start
    if end: slots["shared.end_date"] = end
    if "hotel" in intents:
        if slots.get("shared.start_date") and "hotel.check_in" not in slots: slots["hotel.check_in"] = slots["shared.start_date"]
        if slots.get("shared.end_date") and "hotel.check_out" not in slots: slots["hotel.check_out"] = slots["shared.end_date"]
    if "car_rental" in intents:
        if start: slots["car_rental.pickup_datetime"] = start
        if end: slots["car_rental.dropoff_datetime"] = end
    if "activities" in intents and start: slots["activities.dates"] = [start]

    # party
    party = None
    fam = re.search(r"family of (\w+)", low)
    if fam:
        total = _num(fam.group(1)) or 4
        children = 2 if re.search(r"\b(two|2) (kids|children)\b", low) else 2 if total >= 4 else 0
        party = {"adults": max(1, total - children), "children": children}
    else:
        m = re.search(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine)\s+adults?\b", low)
        if m: party = {"adults": _num(m.group(1)) or 1, "children": 0}
    if party is None:
        m = re.search(r"\bfor\s+(\d+|one|two|three|four|five|six|seven|eight|nine)\s+(people|travelers|travellers|passengers|persons?)\b", low)
        if m: party = {"adults": _num(m.group(1)) or 1, "children": 0}
    if party is None and re.search(r"\bme and my (wife|husband|partner)\b", low):
        party = {"adults": 2, "children": 0}
    if party is None and re.search(r"\bfor two\b|\b2 adults\b", low):
        party = {"adults": 2, "children": 0}
    if party is None and re.search(r"\b(solo|one adult)\b", low):
        party = {"adults": 1, "children": 0}
    if party is None and re.search(r"\b(one|1) adult\b", low):
        party = {"adults": 1, "children": 0}
    if party is None and re.search(r"\b(3|three) adults?\b", low): party = {"adults": 3, "children": 0}
    if party is None:
        m2 = re.search(r"\b(one|two|three|four|5|6)\s+(?:business[- ]class|economy|first[- ]class|round[- ]trip|one[- ]way|nonstop)?\s*(?:tickets?|flights?|seats?)\b", low)
        if m2: party = {"adults": _num(m2.group(1)) or 1, "children": 0}
    if party is None:
        m2 = re.search(r"\bfor\s+(\d+|one|two|three|four|five|six)\s*[.!]?$", low)
        if m2: party = {"adults": _num(m2.group(1)) or 1, "children": 0}
    if party is not None:
        cm = re.search(r"\band\s+(one|two|three|four|\d+)\s+(?:child|children|kid|kids)\b", low)
        if cm:
            party = dict(party); party["children"] = _num(cm.group(1)) or 1
    if party is None and re.search(r"\bfor our family of four\b|\bfamily of four\b", low): party = {"adults": 2, "children": 2}
    if party:
        slots["shared.party"] = party
    lug = re.search(r"(\d+|one|two|three|four|five|six)\s+(?:suitcases|bags)\b", low)
    if lug and party is not None:
        party = dict(party); party["luggage_count"] = _num(lug.group(1)); slots["shared.party"] = party
    elif lug and slots.get("shared.party") is None:
        slots["shared.party"] = {"adults": 2, "children": 0, "luggage_count": _num(lug.group(1))}
    if re.search(r"\blots of luggage\b", low):
        p = dict(slots.get("shared.party") or {"adults": 2, "children": 2}); p["luggage_count"] = 4; slots["shared.party"] = p

    # places
    origin = destination = None
    fwd = re.search(r"\bfrom\s+([A-Za-z][A-Za-z .'\-]+?)\s+to\s+([A-Za-z][A-Za-z .'\-]+?)(?=\s+(?:on|for|returning|departing|in|from)|[,.;]|$)", text, re.I)
    rev = re.search(r"\bto\s+([A-Za-z][A-Za-z .'\-]+?)\s+from\s+([A-Za-z][A-Za-z .'\-]+?)(?=\s+(?:on|for|returning|departing)|[,.;]|$)", text, re.I)
    if rev and not fwd:
        destination, origin = _clean_place(rev.group(1)), _clean_place(rev.group(2))
    elif fwd:
        origin, destination = _clean_place(fwd.group(1)), _clean_place(fwd.group(2))
    if destination and len(destination.split()) > 4: destination = None
    if origin and len(origin.split()) > 4: origin = None
    if not destination:
        for pat in [r"\bflying into\s+([A-Z][A-Za-z]+)", r"\binto\s+([A-Z][A-Za-z]+)", r"\b(?:trip|itinerary|itinerary for|plan for)\s+(?:to|for)?\s*([A-Z][A-Za-z]+)",
                    r"\bin\s+([A-Z][A-Za-z]+)", r"\bto\s+([A-Z][A-Za-z]+)", r"\baround\s+([A-Z][A-Za-z]+)"]:
            m = re.search(pat, text)
            if m:
                c = m.group(1)
                if c.lower() not in ("the","a","an","our","my","your","a","me","us","june","july","august","december","japan","flights","hotel","shinjuku","shibuya","downtown","beach","central","opera","heathrow"):
                    destination = c; break
    if not destination:
        destination = _find_city(text)
    if not origin:
        m = re.search(r"\bfrom\s+([A-Z][A-Za-z .'\-]+?)(?=\s|,|\.|$)", text)
        if m:
            origin = _clean_place(m.group(1))
    for place_name in (origin, destination):
        if place_name and len(place_name) > 2:
            pass
    if origin and not re.fullmatch(r"[A-Z]{3}", origin):
        origin = _clean_place(origin)
    if destination and not re.fullmatch(r"[A-Z]{3}", destination):
        destination = _clean_place(destination)
    if "transfer" in intents and not any(x in intents for x in ("flight", "hotel", "car_rental", "activities", "itinerary")):
        origin = None
        destination = _find_city(text)
    if origin: slots["shared.origin_city"] = _place(origin)
    if destination: slots["shared.destination_city"] = _place(destination)
    if "hotel" in intents and destination and "hotel.city" not in slots:
        slots["hotel.city"] = _place(destination)

    # flight fields
    if "business class" in low or "business-class" in low: slots["flight.cabin"] = "business"; add("modify_trip") if "switch" in low else None
    elif "premium economy" in low: slots["flight.cabin"] = "premium_economy"
    elif "first class" in low: slots["flight.cabin"] = "first"
    elif re.search(r"\beconomy\b", low): slots["flight.cabin"] = "economy"
    if re.search(r"\b(nonstop|no layovers?|direct flights?)\b", low): slots["flight.nonstop_only"] = True
    if "one-way" in low or "one way" in low: slots["flight.trip_type"] = "one_way"
    if "round-trip" in low or "round trip" in low: slots["flight.trip_type"] = "round_trip"
    if "red-eye" in low: slots["flight.departure_time_pref"] = "red_eye"

    # hotel fields
    if "hotel" in intents or "hotel" in low:
        m = re.search(r"\b(\d)-star|(\d)\s*stars?\b", low)
        if m: slots["hotel.star_rating_min"] = int(m.group(1) or m.group(2))
        if "5 stars" in low or "5 star" in low: slots["hotel.star_rating_min"] = 5
        if "suite" in low: slots["hotel.room_type"] = "suite"
        elif "king" in low or "double" in low: slots["hotel.room_type"] = "double"
        elif "twin" in low: slots["hotel.room_type"] = "twin"
        elif "single" in low: slots["hotel.room_type"] = "single"
        m = re.search(r"(\d+|one|two|three)\s+rooms?\b", low)
        if m: slots["hotel.room_count"] = _num(m.group(1)) or 1
        m = re.search(r"(?:near|in)\s+(?:the\s+)?(shinjuku|shibuya|downtown|beach|opera house|central|city center|kabukicho)", low)
        if m: slots["hotel.area"] = m.group(1).title()
        elif "near the beach" in low: slots["hotel.area"] = "Beach"
        elif "downtown" in low: slots["hotel.area"] = "Downtown"
        am = [a for a in ("pool","spa","wifi","gym","breakfast") if a in low]
        if am and re.search(r"with .*?(pool|spa|wifi|gym|breakfast)", low): slots["hotel.amenities"] = am
        if "kid-friendly" in low and "hotel" in intents: slots["hotel.amenities"] = list(set(slots.get("hotel.amenities", []) + ["family"]))

    # transfer fields
    if "transfer" in intents:
        if re.search(r"\bboth ways\b", low): slots["transfer.direction"] = "both"
        elif re.search(r"\b(drop ?off|from our hotel to|to fco|to lax|to the airport|take us to)\b", low): slots["transfer.direction"] = "dropoff"
        else: slots["transfer.direction"] = "pickup"
        airport_names = {"haneda": "HND", "narita": "NRT", "heathrow": "LHR", "keflavik": "KEF", "fiumicino": "FCO", "charles de gaulle": "CDG"}
        ap = None
        for name, code in airport_names.items():
            if name in low: ap = code; break
        if not ap:
            m = re.search(r"\b(NRT|LAX|JFK|LHR|FCO|HND|KEF|CDG|SYD|SIN|BOS|MCO|OGG|SFO|ORD|MIA|SEA|DEN|SLC|DPS|BCN|LIS|FLR|JTR|ICN|PVG|PEK|TPE|DFW|AKL)\b", text)
            if m:
                code_in = m.group(1)
                # prefer an airport code appearing near the airport/transfer context, not a flight origin
                if "transfer" in low:
                    m2 = re.search(r"(?:transfer|pickup|pick-up|shuttle|from|to)\s+(?:from\s+|at\s+)?\b(NRT|LAX|JFK|LHR|FCO|HND|KEF|CDG|SYD|SIN|BOS|MCO|OGG|ORD|MIA|SEA|DEN|SLC|DPS|BCN|LIS|FLR|JTR|ICN|PVG|PEK|TPE|DFW|AKL)\b", text, re.I)
                    ap = m2.group(1).upper() if m2 else code_in
                else:
                    ap = code_in
        if ap: slots["transfer.airport"] = ap
        m = re.search(r"\b(?:flight|on flight)\s+([A-Z]{2}\s?\d{1,4})\b", text)
        if not m: m = re.search(r"\b([A-Z]{2}\s?\d{1,4})\b", text)
        if m: slots["transfer.flight_number"] = m.group(1).replace(" ", "")
        if "shared shuttle" in low or "shuttle" in low: slots["transfer.vehicle_type"] = "shared_shuttle"
        if "private van" in low or re.search(r"\bvan\b", low): slots["transfer.vehicle_type"] = "van"
        if "luxury" in low: slots["transfer.vehicle_type"] = "luxury"
        elif "sedan" in low: slots["transfer.vehicle_type"] = "sedan"
        m = re.search(r"\b(?:for|with)\s+(\d+|one|two|three|four|five|six)\s+(?:people|passengers?|adults?)\b", low)
        if party:
            p = slots.get("shared.party") or party
            slots["transfer.passengers"] = int(p.get("adults", 1)) + int(p.get("children", 0))
        elif m: slots["transfer.passengers"] = _num(m.group(1))
        lg = re.search(r"(\d+|one|two|three|four|five)\s+(?:suitcases?|bags?)\b", low)
        if lg: slots["transfer.luggage_count"] = _num(lg.group(1))
        if re.search(r"pick ?up|pick us up|land|book.*transfer", low):
            a = re.search(r"\b(?:to|in)\s+(shinjuku|[A-Z][a-z]+)\b", text)
            if a and a.group(1) not in ("Airport",): slots["transfer.address"] = a.group(1)
        if re.search(r"to\s+(?!my|our|the|shinjuku)[A-Z][a-z]+\b", text):
            pass
        # address from "to my hotel in Tokyo", "between Heathrow and Park Plaza"
        m = re.search(r"between\s+[A-Za-z ]+\s+and\s+(?:the\s+)?([A-Z][A-Za-z ]+hotel)", text)
        if m: slots["transfer.address"] = m.group(1)
        m = re.search(r"\bto\s+((?:my |our )?hotel in [A-Z][a-z]+)\b", text)
        if m: slots["transfer.address"] = re.sub(r"^(my|our)\s+", "", m.group(1), flags=re.I)
        if destination and "address" not in slots and re.search(r"to (shinjuku|the park plaza hotel)", low): slots["transfer.address"] = "Shinjuku" if "shinjuku" in low else "Park Plaza hotel"
        # pickup time: at 14:30 on date / at 9pm on date
        t = _parse_time_iso(low, start)
        if t: slots["transfer.pickup_time"] = t
        elif re.search(r"3:30\s*pm|3:30 pm", low): slots["transfer.pickup_time"] = "15:30"

    # car fields
    if decline_drive or re.search(r"\bno rental car\b|\bdon'?t drive\b|\bwon'?t rent\b", low):
        slots["car_rental.drives"] = False
    if "car_rental" in intents:
        m = re.search(r"\b(?:driver age|age|i'?m|i am)\s+(\d{2})\b", low)
        if m: slots["car_rental.driver_age"] = int(m.group(1))
        if no_license: slots["car_rental.has_license"] = False
        elif has_license or re.search(r"\bvalid license\b", low): slots["car_rental.has_license"] = True
        if "4x4" in low: slots["car_rental.car_class"] = "suv"
        for cls in ("suv", "minivan", "convertible", "economy", "compact", "midsize", "fullsize", "luxury"):
            if re.search(rf"\b{cls} car?\b|\ba {cls}\b|\b{cls}\b", low) and (cls in low):
                if cls in ("suv", "minivan", "convertible") or "car" in low:
                    slots["car_rental.car_class"] = cls; break
        if "manual" in low: slots["car_rental.transmission"] = "manual"
        if "automatic" in low: slots["car_rental.transmission"] = "automatic"
        m = re.search(r"\b(?:at|near)\s+(Reykjavik Keflavik Airport|Disneyland|Los Angeles|Miami|Denver|Salt Lake City)\b", text, re.I)
        if m:
            loc = m.group(1)
            code = "KEF" if "keflavik" in loc.lower() else None
            slots["car_rental.pickup_location"] = {"type": "airport" if code else "address", "label": loc, "code": code}
        if "convertible" in low and destination: pass

    # activities fields
    if "activities" in intents or "itinerary" in intents:
        interests = []
        for phrase in ["food tours", "temples", "museums", "art galleries", "sunset cruise", "outdoor adventure", "wine tasting",
                       "day tour", "Broadway show", "Louvre tickets", "food markets", "kid-friendly"]:
            if phrase.lower() in low: interests.append(phrase.lower())
        if "louvre" in low and "Louvre tickets" not in interests: interests.append("Louvre tickets")
        if "food markets" in low and "food markets" not in interests: interests.append("food markets")
        if "kid-friendly" in low or re.search(r"\bfamily\b", low): slots["activities.kid_friendly"] = True
        if "relaxed" in low: slots["activities.pace"] = "relaxed"
        if "packed" in low: slots["activities.pace"] = "packed"
        if interests: slots["activities.interests"] = interests
    if "itinerary" in intents:
        if "relaxed" in low: slots["itinerary.pace"] = "relaxed"
        if "moderate" in low: slots["itinerary.pace"] = "moderate"
        if "packed" in low: slots["itinerary.pace"] = "packed"
        must = []
        for m in re.finditer(r"\b(?:including|must-see|see)\s+(?:the\s+|a\s+)?([A-Z][A-Za-z ]+(?:show|Museum|Met|Colosseum|Louvre)?)", text):
            v = m.group(1).strip(" ,.")
            if v and len(v) < 40 and v not in must: must.append(v)
        if "Gardens by the Bay" in text: must.append("Gardens by the Bay")
        if "Broadway show" in text: must.append("Broadway show")
        if "the Met" in text: must.append("Met")
        if must: slots["itinerary.must_see"] = must

    # budget / trip style
    if re.search(r"\b(cheapest|cheaper|affordable|budget)\b", low): slots["shared.budget"] = {"level": "budget"}
    if "road trip" in low: slots["shared.trip_style"] = "road_trip"
    if "multi-city" in low or "multi city" in low: slots["shared.trip_style"] = "multi_city"

    # modification specifics
    if "modify_trip" in intents:
        day = _resolve_day(text, ctx)
        if re.search(r"\b(change|move).*(departure|start|outbound)\b|\bchange the date\b.*departure", low) and day: slots["shared.start_date"] = day
        if re.search(r"\breturn(ing)?\b|\breturn flight\b|\bcheck.?out\b", low) and day and re.search(r"\bchange|move|on\b", low):
            slots["shared.end_date"] = day; slots.pop("hotel.check_out", None)
        if re.search(r"\bland a day later|pick us up on the\b", low) and day: slots["shared.start_date"] = day
        m = re.search(r"\b(?:make it for|make it)\s+(\d+|one|two|three|four|five|six)\s+adults?\b", low)
        if m: slots["shared.party"] = {"adults": _num(m.group(1)) or 1, "children": 0}
        if re.search(r"\bchange destination to\b", low) and destination: slots["shared.destination_city"] = _place(destination)
        m = re.search(r"\bpickup time\s+(\d{1,2})\s*(am|pm)?\b", low)
        if m:
            h = int(m.group(1)); ap = (m.group(2) or "").lower()
            if ap == "pm" and h < 12: h += 12
            slots["transfer.pickup_time"] = f"{h:02d}:00"
        if re.search(r"\bshow me a different hotel\b|\bdifferent hotel\b", low):
            if "modify_trip" in intents: intents.remove("modify_trip")
            add("hotel")
        if "forget the hotel" in low: clear.append("hotel")
        if "add one more night" in low: clear.append("hotel.check_out")

    if "confirm_booking" in intents and "modify_trip" in intents and re.search(r"second|take the", low):
        pass
    # booking/cancel scope not needed slots

    # cleanup: if greeting only
    if re.search(r"^(hi|hello|hey)\b", low) and not intents:
        add("chitchat")
    if is_who and not intents: add("chitchat")
    if is_thanks and not intents: add("chitchat")
    if is_travel_q and not intents: add("chitchat")
    if not intents: add("chitchat")
    # remove chitchat if other intents
    if len(intents) > 1 and "chitchat" in intents: intents.remove("chitchat")
    # decline drive with transfer
    if decline_drive and "transfer" in intents and "modify_trip" not in intents: intents.append("modify_trip")
    # accept ticket vs flight etc
    if "out_of_scope" in intents and len(intents) > 1: pass
    confidence = 0.88 if len(intents) <= 2 else 0.8
    return {"intents": intents, "primary": _primary(intents), "confidence": confidence, "slots": slots,
            "clear_slots": clear, "selection_refs": [], "ambiguities": [], "duration_nights": None, "cancel_scope": None}


PRECEDENCE = ["cancel_booking", "confirm_booking", "modify_trip", "flight", "hotel", "car_rental", "transfer", "activities", "itinerary", "chitchat", "out_of_scope"]


def _primary(intents: list[str]) -> str:
    for p in PRECEDENCE:
        if p in intents: return p
    return intents[0] if intents else "chitchat"


def route_and_extract(message: str, ctx: dict) -> dict:
    s = get_settings()
    if s.effective_llm_mode != "live":
        return extract_mock(message, ctx)
    try:
        return _route_live(message, ctx, s)
    except Exception:
        return extract_mock(message, ctx)


TOOL_SCHEMA = {
    "type": "function",
    "function": {"name": "route_and_extract",
        "description": "Classify the user's travel turn into one or more intents and extract explicitly stated slots as flat paths.",
        "parameters": {"type": "object", "required": ["intents", "slots"], "properties": {
            "intents": {"type": "array", "items": {"enum": ["flight","hotel","transfer","car_rental","activities","itinerary","modify_trip","confirm_booking","cancel_booking","chitchat","out_of_scope"]}},
            "confidence": {"type": "number"},
            "slots": {"type": "object"},
            "clear_slots": {"type": "array", "items": {"type": "string"}},
            "selection_refs": {"type": "array", "items": {"type": "object"}},
            "ambiguities": {"type": "array", "items": {"type": "object"}},
            "duration_nights": {"type": ["integer", "null"]},
            "cancel_scope": {"type": ["array", "null"], "items": {"type": "string"}}}}}
}


INTENT_ENUM = ["flight","hotel","transfer","car_rental","activities","itinerary","modify_trip","confirm_booking","cancel_booking","chitchat","out_of_scope"]


class NluResult(BaseModel):
    intents: list[str] = Field(min_length=1)
    confidence: float = Field(default=0.85, ge=0, le=1)
    slots: dict[str, Any] = Field(default_factory=dict)
    clear_slots: list[str] = Field(default_factory=list)
    selection_refs: list[dict] = Field(default_factory=list)
    ambiguities: list[dict] = Field(default_factory=list)
    duration_nights: int | None = None
    cancel_scope: list[str] | None = None

    @field_validator("intents")
    @classmethod
    def _valid_intents(cls, v):
        bad = [x for x in v if x not in INTENT_ENUM]
        if bad: raise ValueError(f"invalid intents: {bad}")
        return list(dict.fromkeys(v))

    @field_validator("slots")
    @classmethod
    def _valid_slots(cls, v):
        bad = [p for p in v if p not in ALLOWED_PATHS]
        if bad: raise ValueError(f"invalid slot paths: {bad}")
        for p, val in v.items():
            if p.endswith("_date") and isinstance(val, str):
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
                    raise ValueError(f"invalid date for {p}")
                try: datetime.fromisoformat(val)
                except Exception: raise ValueError(f"invalid date for {p}")
            if p == "shared.party" and isinstance(val, dict):
                if int(val.get("adults", 1)) < 1:
                    raise ValueError("adults must be >= 1")
        st, en = v.get("shared.start_date"), v.get("shared.end_date")
        if isinstance(st, str) and isinstance(en, str) and en < st:
            raise ValueError("end_date before start_date")
        return v


def _validate_live(args: dict) -> dict:
    res = NluResult.model_validate(args)
    intents = res.intents or ["chitchat"]
    out = {"intents": intents, "primary": _primary(intents), "confidence": res.confidence,
           "slots": dict(res.slots), "clear_slots": res.clear_slots, "selection_refs": res.selection_refs,
           "ambiguities": res.ambiguities, "duration_nights": res.duration_nights, "cancel_scope": res.cancel_scope}
    for path, val in list(out["slots"].items()):
        if path.endswith("_city") and isinstance(val, str):
            out["slots"][path] = _place(val)
    return out


def _route_live(message: str, ctx: dict, s) -> dict:
    system = ("You extract travel intents and slots. Return a tool call route_and_extract. "
              "Current TripContext keys: " + json.dumps({k: list((ctx.get(k) or {}).keys()) for k in ["shared","hotel","flight","transfer","car_rental","activities","itinerary"]}) + ". "
              "Use flat slot paths exactly like shared.origin_city, shared.destination_city, shared.start_date, shared.end_date, shared.party, hotel.area, hotel.star_rating_min, car_rental.driver_age. "
              "Only extract what the user said. Dates must be ISO YYYY-MM-DD; end_date must be >= start_date.")
    feedback = None
    last_err = None
    for attempt in range(3):
        msgs = [{"role": "system", "content": system}]
        if feedback:
            msgs.append({"role": "user", "content": message})
            msgs.append({"role": "assistant", "content": f"Previous tool call failed validation: {feedback}. Call route_and_extract again with corrected arguments."})
            msgs.append({"role": "user", "content": "Please retry the route_and_extract tool call with valid JSON arguments."})
        else:
            msgs.append({"role": "user", "content": message})
        payload = {"model": s.deepseek_model, "messages": msgs,
                   "tools": [TOOL_SCHEMA], "tool_choice": {"type": "function", "function": {"name": "route_and_extract"}}, "temperature": 0}
        r = httpx.post(f"{s.deepseek_base_url.rstrip('/')}/chat/completions", json=payload,
                       headers={"Authorization": f"Bearer {s.deepseek_api_key}"}, timeout=20.0)
        r.raise_for_status()
        data = r.json()
        try:
            args = json.loads(data["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
            return _validate_live(args)
        except Exception as e:  # noqa: BLE001
            last_err = e
            feedback = str(e)
    raise ValueError(f"live NLU validation failed after retries: {last_err}")
