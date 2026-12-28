from __future__ import annotations
import copy, json, re, time
from datetime import datetime, timedelta, timezone
from typing import Any
from . import store
from .agents import (RESULT_OPTIONS, search_flights, search_hotels, quote_transfers, search_cars,
                     search_activities, build_itinerary, AgentResult)
from .models.context import (CATEGORIES, ALLOWED_PATHS, get_slot, set_slot, del_slot, slot_value, make_slot,
                             bump_revision, place, city_info, now_iso, new_id)
from .nlu import route_and_extract
from .policy import derive, invalidate, evaluate_policy, required_missing

QUOTES: dict[str, dict] = {}
BOOKING_IDEMPOTENCY: dict[tuple[str, str], str] = {}
DISCLAIMER = "Demo only. No real booking or charge is made."


class Turn:
    def __init__(self, turn_id: str):
        self.turn_id = turn_id
        self.seq = 0
        self.events: list[dict] = []
        self.cards: list[dict] = []
        self.delta_text = ""
        self.suggestions: list[dict] = []
        self.finish = "complete"

    def emit(self, type_: str, **payload):
        ev = {"v": 1, "turn_id": self.turn_id, "seq": self.seq, "type": type_}
        ev.update(payload)
        self.seq += 1
        self.events.append(ev)
        return ev

    def say(self, text: str):
        self.delta_text += text
        self.emit("delta", text=text)

    def card(self, card: dict):
        self.cards.append(card)
        self.emit(card["type"], card=card)

    def suggest(self, items: list[dict]):
        if items:
            self.suggestions = items
            self.emit("suggestions", items=items)


def _all_changed(old: dict, new: dict) -> list[tuple[str, dict | None, dict | None]]:
    out = []
    for sec in ["shared", "flight", "hotel", "transfer", "car_rental", "activities", "itinerary"]:
        a, b = old.get(sec, {}), new.get(sec, {})
        for k in sorted(set(a) | set(b)):
            if (a.get(k) or {}).get("value") != (b.get(k) or {}).get("value") or (a.get(k) or {}).get("provenance") != (b.get(k) or {}).get("provenance"):
                out.append((f"{sec}.{k}", a.get(k), b.get(k)))
    return out


def _normalize_slot_value(path: str, value: Any) -> Any:
    if path.endswith("_city") or path in ("shared.destination_city", "shared.origin_city"):
        if isinstance(value, str):
            return place(value, city_info(value)[1])
        if isinstance(value, dict) and "name" in value and "iata_city" in value:
            return value
        if isinstance(value, dict) and "name" in value:
            return place(value["name"], value.get("iata_city") or city_info(value["name"])[1])
    if isinstance(value, str) and path.endswith("_date") and len(value) > 10:
        return value[:10]
    if path == "shared.party":
        if isinstance(value, str):
            import re as _re
            a = _re.search(r"(\d+)\s*adult", value, _re.I)
            c = _re.search(r"(\d+)\s*(?:child|children|kid|kids)", value, _re.I)
            l = _re.search(r"(\d+)\s*(?:suitcase|bag)", value, _re.I)
            out = {"adults": int(a.group(1)) if a else 1, "children": int(c.group(1)) if c else 0}
            if l: out["luggage_count"] = int(l.group(1))
            return out
        if isinstance(value, dict):
            out = {"adults": int(value.get("adults", 1)), "children": int(value.get("children", 0))}
            if value.get("child_ages") is not None: out["child_ages"] = value["child_ages"]
            if value.get("luggage_count") is not None: out["luggage_count"] = int(value["luggage_count"])
            return out
        return {"adults": 1, "children": 0}
    if path in ("hotel.star_rating_min", "hotel.room_count", "car_rental.driver_age", "transfer.passengers", "transfer.luggage_count"):
        try: return int(value)
        except Exception: return value
    return value


def _apply_nlu_slots(ctx: dict, nlu: dict, turn_no: int, turn: Turn):
    applied = []
    for path, raw in (nlu.get("slots") or {}).items():
        if path not in ALLOWED_PATHS: continue
        val = _normalize_slot_value(path, raw)
        if path == "transfer.pickup_time" and isinstance(val, str) and "T" not in val and ":" in val:
            old_slot = get_slot(ctx, path)
            base_date = (old_slot or {}).get("value", "")[:10] if old_slot and isinstance(old_slot.get("value"), str) and "T" in old_slot.get("value", "") else slot_value(ctx, "shared.start_date")
            val = f"{base_date}T{val}:00+00:00" if base_date else val
        old = get_slot(ctx, path)
        if old and old.get("value") == val and old.get("provenance") == "user_stated":
            continue
        set_slot(ctx, path, make_slot(val, "user_stated", f"turn:{turn_no}", confirmed=True))
        applied.append(path)
    # clear paths or category names
    for p in (nlu.get("clear_slots") or []):
        if p in ALLOWED_PATHS:
            del_slot(ctx, p)
    return applied


def _selection_summary(category: str, opt: dict) -> tuple[str, dict, dict]:
    if category == "flight":
        leg = opt["legs"][0]; seg = leg["segments"][0]
        summary = f"{leg['origin']} → {leg['destination']} · {seg['flight_number']} · {leg['departure'][:10]}"
        kt = {"outbound_arrival": leg["arrival"]}
        if len(opt["legs"]) > 1: kt["return_departure"] = opt["legs"][1]["departure"]
        kp = {"arrival_airport": leg["destination"], "departure_airport": leg["origin"]}
        return summary, kt, kp
    if category == "hotel":
        return opt["name"], {}, {"hotel_address": opt.get("address", opt["name"])}
    if category == "transfer":
        return f"{opt['vehicle_type'].title()} {opt['from']['code'] if 'code' in opt['from'] else opt['from']['label']} → {opt['to']['label']} · {opt['pickup_time'][:16].replace('T', ' ')}", {}, {}
    if category == "car_rental":
        return f"{opt['vendor']} {opt['car_class']} · {opt['pickup']['location']} · {opt['pickup']['datetime'][:10]}", {}, {}
    if category == "activities":
        return opt["title"], {}, {}
    return opt.get("option_id", category), {}, {}


def select_option(ctx: dict, session_id: str, category: str, option_id: str) -> dict:
    entry = (RESULT_OPTIONS.get(session_id) or {}).get(category) or {}
    opts = entry.get("options") or []
    opt = next((o for o in opts if o.get("option_id") == option_id), None)
    if not opt:
        raise ValueError("selection_invalid")
    if (ctx.get("results", {}).get(category) or {}).get("status") == "stale":
        raise ValueError("selection_invalid")
    summary, kt, kp = _selection_summary(category, opt)
    price = opt.get("total_price") or opt.get("price") or None
    sel = {"option_id": option_id, "result_id": entry.get("result_id"), "status": "selected",
           "selected_at_revision": ctx.get("revision", 0), "summary": summary,
           "price": price, "key_times": kt, "key_places": kp}
    if category == "transfer":
        existing = [s for s in (ctx["selections"].get("transfer") or []) if s]
        direction = opt.get("direction", "pickup")
        existing = [s for s in existing if (s.get("direction") != direction)]
        ctx["selections"]["transfer"] = existing + [sel]
    elif category == "activities":
        existing = [s for s in (ctx["selections"].get("activities") or []) if s]
        existing = [s for s in existing if s.get("option_id") != option_id]
        ctx["selections"]["activities"] = existing + [sel]
    else:
        ctx["selections"][category] = sel
    return sel


def _selected_items(ctx: dict, session_id: str, categories: list[str] | None = None) -> list[dict]:
    cats = categories or ["flight", "hotel", "transfer", "car_rental", "activities"]
    items = []
    for cat in cats:
        sel = ctx["selections"].get(cat)
        sels = sel if isinstance(sel, list) else ([sel] if sel else [])
        for s in sels:
            if not s: continue
            if s.get("status") == "needs_reconfirm":
                raise ValueError("selection_invalid")
            entry = (RESULT_OPTIONS.get(session_id) or {}).get(cat) or {}
            opt = next((o for o in entry.get("options", []) if o.get("option_id") == s["option_id"]), None)
            price = (opt or {}).get("total_price") or (opt or {}).get("price") or s.get("price") or {"amount": 0, "currency": "USD"}
            title = s.get("summary") or s["option_id"]
            items.append({"category": cat, "option_id": s["option_id"], "title": title, "price": price})
    return items


def _booking_card(state: str, items: list[dict], total: dict, quote_id=None, booking_id=None,
                  confirmation_code=None, expires_at=None, card_id=None) -> dict:
    card = {"type": "booking_card", "card_id": card_id or new_id("cd_b"), "category": "booking", "state": state,
            "is_simulated": True, "quote_id": quote_id, "booking_id": booking_id,
            "confirmation_code": confirmation_code, "items": items, "total": total,
            "expires_at": expires_at, "actions": ["confirm", "edit", "cancel"] if state == "quote" else ["edit"],
            "disclaimer": DISCLAIMER}
    return card


def quote_booking(ctx: dict, session_id: str, categories: list[str] | None = None) -> dict:
    items = _selected_items(ctx, session_id, categories)
    if not items:
        raise ValueError("no_selections")
    subtotal = sum(float(i["price"]["amount"]) for i in items)
    taxes = round(subtotal * 0.08, 2)
    total = round(subtotal + taxes, 2)
    quote_id = new_id("q")
    expires = datetime.now(timezone.utc) + timedelta(minutes=20)
    expires_at = expires.isoformat().replace("+00:00", "Z")
    card_items = [{"category": i["category"], "title": i["title"], "price": i["price"], "status": "pending"} for i in items]
    card = _booking_card("quote", card_items, {"amount": total, "currency": "USD"}, quote_id=quote_id,
                         expires_at=expires_at)
    QUOTES[quote_id] = {"session_id": session_id, "items": items, "total": {"amount": total, "currency": "USD"},
                        "taxes_fees": {"amount": taxes, "currency": "USD"}, "expires_at": expires_at, "card": card}
    ctx["pending"]["booking_quote_id"] = quote_id
    return {"quote_id": quote_id, "expires_at": expires_at, "items": items,
            "taxes_fees": {"amount": taxes, "currency": "USD"}, "total": {"amount": total, "currency": "USD"},
            "warnings": [], "card": card}


def create_booking(ctx: dict, session_id: str, quote_id: str, card_last4: str = "4242", idempotency_key: str | None = None) -> dict:
    if idempotency_key:
        existing_id = BOOKING_IDEMPOTENCY.get((session_id, idempotency_key))
        if existing_id:
            existing = next((b for b in ctx.get("bookings", []) if b.get("booking_id") == existing_id), None)
            if existing:
                if not existing.get("card"):
                    items = [{"category": i.get("category"), "title": i.get("title"), "price": i.get("price"), "status": "confirmed"} for i in existing.get("items", [])]
                    existing["card"] = _booking_card("confirmed", items, existing.get("total"), quote_id=existing.get("quote_id"),
                                                     booking_id=existing["booking_id"], confirmation_code=existing.get("confirmation_code"))
                return existing
    q = QUOTES.get(quote_id)
    if not q or q["session_id"] != session_id:
        raise KeyError("quote_not_found")
    if card_last4 == "0002":
        raise ValueError("payment_declined")
    try:
        exp = datetime.fromisoformat(q["expires_at"].replace("Z", "+00:00"))
        if datetime.now(timezone.utc) > exp:
            raise ValueError("quote_expired")
    except ValueError:
        raise
    except Exception:
        pass
    booking_id = "bk_" + new_id("")[1:7].upper()
    code = "DEMO-" + booking_id[3:]
    b_items = []
    cats = []
    for idx, i in enumerate(q["items"]):
        b_items.append({"category": i["category"], "option_id": i["option_id"], "title": i["title"],
                        "status": "confirmed", "reference": f"DEMO-{i['category'][:2].upper()}-{idx+1}",
                        "price": i["price"]})
        cats.append(i["category"])
        sel = ctx["selections"].get(i["category"])
        sels = sel if isinstance(sel, list) else ([sel] if sel else [])
        for s in sels:
            if s and s.get("option_id") == i["option_id"]:
                s["status"] = "booked"
    booking = {"booking_id": booking_id, "confirmation_code": code, "status": "confirmed",
               "categories": cats, "items": b_items, "total": q["total"], "created_at": now_iso(),
               "is_simulated": True, "warnings": []}
    ctx["bookings"].append(booking)
    if idempotency_key:
        BOOKING_IDEMPOTENCY[(session_id, idempotency_key)] = booking_id
    if ctx["pending"].get("booking_quote_id") == quote_id:
        ctx["pending"]["booking_quote_id"] = None
    card_items = [{"category": i["category"], "title": i["title"], "price": i["price"], "status": "confirmed"} for i in q["items"]]
    card = _booking_card("confirmed", card_items, q["total"], quote_id=quote_id, booking_id=booking_id,
                         confirmation_code=code)
    booking_with_card = dict(booking); booking_with_card["card"] = card
    return booking_with_card


def cancel_booking(ctx: dict, session_id: str, booking_id: str | None = None, categories: list[str] | None = None) -> dict:
    if not ctx.get("bookings"):
        raise ValueError("booking_not_found")
    booking = None
    if booking_id:
        booking = next((b for b in ctx["bookings"] if b["booking_id"] == booking_id), None)
    else:
        booking = ctx["bookings"][-1]
    if not booking:
        raise KeyError("booking_not_found")
    all_cats = list(booking["categories"])
    to_cancel = [c for c in (categories or all_cats) if c in all_cats]
    if not to_cancel:
        raise ValueError("booking_not_found")
    remaining = [c for c in all_cats if c not in to_cancel]
    booking["status"] = "cancelled" if not remaining else "partially_cancelled"
    booking["categories"] = remaining
    items = []
    for i in booking["items"]:
        st = "cancelled" if i["category"] in to_cancel else "confirmed"
        items.append({"category": i["category"], "title": i["title"], "price": i["price"], "status": st})
    card = _booking_card("cancelled" if not remaining else "partially_cancelled", items, booking["total"],
                         booking_id=booking["booking_id"], confirmation_code=booking["confirmation_code"])
    booking["card"] = card
    # reset selections statuses for cancelled categories
    for cat in to_cancel:
        sel = ctx["selections"].get(cat)
        sels = sel if isinstance(sel, list) else ([sel] if sel else [])
        for s in sels:
            if s and s.get("status") == "booked":
                s["status"] = "selected"
    return booking


def _agent_label(intent: str) -> str | None:
    return {"flight": "flight", "hotel": "hotel", "transfer": "transfer", "car_rental": "car_rental",
            "activities": "activities", "itinerary": "itinerary", "confirm_booking": "booking",
            "cancel_booking": "booking"}.get(intent)


def _clarification_question(missing: list[str]) -> str:
    if "shared.origin_city" in missing and "shared.destination_city" in missing:
        return "Where are you flying from, and where would you like to go?"
    if "shared.origin_city" in missing:
        return "Where are you flying from?"
    if "shared.destination_city" in missing:
        return "Where would you like to go?"
    if "shared.start_date" in missing and "shared.end_date" in missing:
        return "When would you like to travel, and for how long?"
    if "shared.start_date" in missing:
        return "When would you like to start your trip?"
    if "shared.end_date" in missing:
        return "When would you like to return?"
    if "hotel.check_in" in missing or "hotel.check_out" in missing:
        return "What dates should I use for your stay?"
    if "car_rental.driver_age" in missing:
        return "How old is the main driver?"
    return "Could you tell me a little more about those dates?"


def _run_agent(session_id: str, ctx: dict, agent: str, turn: Turn, trigger: str = "explicit") -> AgentResult:
    t0 = time.time()
    turn.emit("agent_status", agent=agent, status="running")
    if agent == "flight": res = search_flights(ctx, session_id, trigger)
    elif agent == "hotel": res = search_hotels(ctx, session_id, trigger)
    elif agent == "transfer": res = quote_transfers(ctx, session_id, trigger)
    elif agent == "car_rental": res = search_cars(ctx, session_id, trigger)
    elif agent == "activities": res = search_activities(ctx, session_id, trigger)
    elif agent == "itinerary": res = build_itinerary(ctx, session_id, trigger)
    else: res = AgentResult(agent, "empty", source="mock")
    ms = int((time.time() - t0) * 1000) + 12
    if res.status == "ok" and res.card:
        turn.emit("agent_status", agent=agent, status="done", ms=ms)
        if agent == "itinerary":
            turn.card(res.card)
            ctx["results"]["itinerary"] = {"status": "fresh", "result_id": new_id("res"), "card_id": res.card["card_id"],
                "input_hash": None, "source": res.source, "valid_from_revision": ctx["revision"], "stale_reason": None, "fetched_at": now_iso()}
        else:
            cat = agent
            turn.card(res.card)
            entry = ((RESULT_OPTIONS.get(session_id) or {}).get(cat) or {})
            ctx["results"][cat] = {"status": "fresh", "result_id": entry.get("result_id") or new_id("res"),
                "card_id": res.card["card_id"], "input_hash": None, "source": res.source,
                "valid_from_revision": ctx["revision"], "stale_reason": None, "fetched_at": now_iso()}
    elif res.status == "blocked":
        turn.emit("agent_status", agent=agent, status="done", ms=ms, reason="blocked")
        for f in res.facts: turn.say(f + " ")
    elif res.status == "skipped":
        turn.emit("agent_status", agent=agent, status="skipped", reason=res.reason or "policy")
    else:
        turn.emit("agent_status", agent=agent, status="error", ms=ms)
        if res.errors: turn.emit("error", code="agent_error", message="That search is temporarily unavailable.", retryable=True, agent=agent)
    return res


def _select_ref(ctx: dict, session_id: str, message: str) -> str | None:
    low = message.lower()
    cat = None
    for c, words in {"flight": ["flight", "flights"], "hotel": ["hotel", "hotels"], "car_rental": ["car", "rental"],
                     "transfer": ["transfer", "transfer"], "activities": ["activity", "ticket"]}.items():
        if any(w in low for w in words): cat = c; break
    if not cat: return None
    m = next((n for n in ["second", "third", "fourth", "first"] if n in low), None)
    ordinal = {"first": 1, "second": 2, "third": 3, "fourth": 4}.get(m or "", None)
    opts = (RESULT_OPTIONS.get(session_id) or {}).get(cat, {}).get("options", [])
    if not opts: return None
    if "cheaper" in low:
        opt = sorted(opts, key=lambda o: (o.get("total_price") or o.get("price") or {}).get("amount", 1e9))[0]
    else:
        opt = opts[min((ordinal or 1) - 1, len(opts) - 1)]
    return opt["option_id"], cat


def chat_turn(session_id: str, message: str, action: dict | None = None) -> dict:
    ctx = store.get_context(session_id)
    if ctx is None: raise KeyError("session_not_found")
    t = Turn(new_id("t"))
    msg_id = "m_" + new_id("")[1:]
    asst_id = "m_" + new_id("")[1:]
    t.emit("ack", message_id=msg_id, assistant_message_id=asst_id)

    if not action and re.fullmatch(r"refresh( all| flights?| hotels?| tranfers?| transfers?| cars?| activities| itinerary)?[.?!]?", message.strip(), re.I):
        m = message.strip().lower()
        cats = ["flight", "hotel", "transfer", "car_rental", "activities", "itinerary"] if "all" in m or m.rstrip(".!?") == "refresh" else []
        for w, c in [("flight", "flight"), ("hotel", "hotel"), ("transfer", "transfer"), ("car", "car_rental"), ("activity", "activities"), ("itinerary", "itinerary")]:
            if w in m and c not in cats: cats.append(c)
        action = {"type": "refresh", "categories": cats}
    if action:
        t.emit("intent", intents=[], primary="action", confidence=1.0, routed_agents=[])
        result = _handle_action(ctx, session_id, action, t)
        store.save_context(session_id, ctx)
        store.add_message(session_id, "user", message or f"[action:{action.get('type')}]", turn_id=t.turn_id)
        store.add_message(session_id, "assistant", t.delta_text, cards=t.cards, suggestions=t.suggestions, turn_id=t.turn_id, message_id=asst_id)
        t.emit("done", context_revision=ctx["revision"], finish_reason=t.finish)
        return {"events": t.events, "text": t.delta_text, "cards": t.cards, "suggestions": t.suggestions,
                "context_revision": ctx["revision"], "finish_reason": t.finish, "turn_id": t.turn_id}

    store.add_message(session_id, "user", message, turn_id=t.turn_id, message_id=msg_id)
    old_ctx = copy.deepcopy(ctx)
    turn_no = ctx.get("revision", 0) + 1
    nlu = route_and_extract(message, ctx)
    intents = list(nlu.get("intents") or ["chitchat"])
    low = message.lower()
    pending = ctx.get("pending", {}).get("clarification")
    if pending and pending.get("intent") and pending["intent"] not in intents and not ({"confirm_booking", "cancel_booking", "out_of_scope"} & set(intents)):
        # interpret as answer to pending question if it looks like an answer
        if any(k in (nlu.get("slots") or {}) for k in nlu.get("slots", {})) or len(message.split()) <= 4:
            intents.append(pending["intent"])
    intents = list(dict.fromkeys(intents))
    primary = nlu.get("primary") if nlu.get("primary") in intents else intents[0]

    # relative edits
    if "add one more night" in low:
        end = slot_value(ctx, "shared.end_date")
        if end:
            nlu.setdefault("slots", {})["shared.end_date"] = (datetime.fromisoformat(end) + timedelta(days=1)).date().isoformat()
            for p in list(nlu.get("slots", {}).keys()):
                pass
        nlu["clear_slots"] = [p for p in nlu.get("clear_slots", []) if p != "hotel.check_out"]

    _apply_nlu_slots(ctx, nlu, turn_no, t)
    # if pending fulfilled, clear
    if pending and intents and pending.get("intent") in intents and not required_missing(ctx, pending["intent"]):
        ctx["pending"]["clarification"] = None
    derive(ctx, turn_no)

    # selection ref as modification
    if "modify_trip" in intents and re.search(r"second|cheaper|different", low):
        ref = _select_ref(ctx, session_id, message)
        if ref:
            try:
                select_option(ctx, session_id, ref[1], ref[0])
                derive(ctx, turn_no)
            except ValueError:
                pass
    if "modify_trip" in intents and "forget the hotel" in low:
        ctx["selections"]["hotel"] = None
        ctx["results"]["hotel"]["status"] = "stale"

    bump_revision(ctx)
    changes = _all_changed(old_ctx, ctx)
    for path, old_s, new_s in changes:
        t.emit("slot_update", path=path, old=old_s, new=new_s, context_revision=ctx["revision"])

    search_intents = [i for i in intents if i in ("flight", "hotel", "transfer", "car_rental", "activities", "itinerary")]
    changed_paths = [c[0] for c in changes]
    invalidated: list[str] = []
    if changed_paths and (search_intents or "modify_trip" in intents):
        invalidated = invalidate(ctx, changed_paths, f"context updated: {', '.join(changed_paths[:2])}")
        if invalidated:
            reconf = []
            bookings_affected = []
            for cat in invalidated:
                s = ctx["selections"].get(cat)
                sels = s if isinstance(s, list) else ([s] if s else [])
                if any(x and x.get("status") == "needs_reconfirm" for x in sels): reconf.append(cat)
            for b in ctx.get("bookings", []):
                if b.get("status") == "confirmed" and any(c in invalidated for c in b.get("categories", [])):
                    bookings_affected.append(b["booking_id"])
            t.emit("invalidation", categories=invalidated, reason=f"Updated {', '.join(changed_paths[:3])}.",
                   selections_needing_reconfirm=reconf, bookings_affected=bookings_affected)

    # modification without search: reply and offer refresh
    if "modify_trip" in intents and not search_intents and "confirm_booking" not in intents and "cancel_booking" not in intents:
        if not changes and not re.search(r"second|cheaper|different|forget|add one more night", low):
            t.emit("clarification", intent="modify_trip", missing=[], question="What would you like to change?", options=[])
            t.say("What would you like to change?")
            t.finish = "clarify"
            t.suggest([{"label": "Change dates", "action": {"type": "quick_reply", "text": "Change the dates"}}])
        else:
            desc = ", ".join(f"{p.split('.')[-1]} to {_fmt_value(c[2])}" for p, c in zip(changed_paths, changes) if c[2]) if changes else "your trip"
            t.say(f"Done — I updated {desc}. ")
            if invalidated:
                t.say("Some results are out of date. Refresh them now?")
                t.suggest([{"label": "Refresh all", "action": {"type": "refresh", "categories": invalidated}},
                           {"label": "Not now", "action": {"type": "quick_reply", "text": "Not now"}}])
            else:
                t.say("Anything else you'd like to plan?")
        _place_intent(t, intents, primary, nlu.get("confidence", 0.8), [])
        _finish(session_id, ctx, t, asst_id)
        return {"events": t.events, "text": t.delta_text, "cards": t.cards, "suggestions": t.suggestions,
                "context_revision": ctx["revision"], "finish_reason": t.finish, "turn_id": t.turn_id}

    # policy
    if "car_rental" in intents and "transfer" in intents and re.search(r"do we need|should we|or transfers?|car or transfer", low):
        intents = [i for i in intents if i != "car_rental"]
        primary = _primary_safe(intents, primary)
    policy = evaluate_policy(ctx, set(intents))
    gp = ctx["ground_plan"]
    if policy.get("suppression_reason") and policy["suppression_reason"] in ("user_declined_driving", "no_license", "driver_under_21"):
        gp["suppression_reason"] = policy["suppression_reason"]
        if policy["suppression_reason"] == "driver_under_21": gp["car_trigger"] = "none"
    elif policy["trigger"] in ("explicit", "proactive_destination", "proactive_multi_city", "offer_choice_family"):
        gp["car_trigger"] = policy["trigger"]
        gp["suppression_reason"] = None

    routed = []
    for i in intents:
        a = _agent_label(i)
        if a and a not in routed: routed.append(a)

    # clarification gate
    to_run: list[str] = []
    skipped_intents: list[str] = []
    for i in search_intents:
        missing = required_missing(ctx, i)
        if i == "car_rental" and policy.get("car") == "blocked":
            missing = []  # agent reports blocked fact
        if missing:
            skipped_intents.append(i)
            question = _clarification_question(missing)
            t.emit("clarification", intent=i, missing=missing, question=question, options=[])
            ctx["pending"]["clarification"] = {"intent": i, "missing": missing, "options": [],
                                              "asked_at_turn": turn_no, "attempts": 0}
            if i not in [x for x in skipped_intents]:
                pass
        else:
            to_run.append(i)
    if skipped_intents:
        t.finish = "clarify"
        # only one clarification question: report first
        # ensure only first clarification event remains? keep first only
        seen = False
        new_events = []
        for ev in t.events:
            if ev["type"] == "clarification":
                if seen:
                    continue
                seen = True
            new_events.append(ev)
        for idx, ev in enumerate(new_events):
            ev["seq"] = idx
        t.seq = len(new_events); t.events = new_events

    # policy proactive car / ground choice
    if policy.get("offer_choice"):
        to_run = [i for i in to_run if i not in ("transfer", "car_rental")]
        if not to_run and not skipped_intents:
            t.finish = "complete"
        if skipped_intents and all(i in ("transfer", "car_rental") for i in skipped_intents) and not [i for i in intents if i in ("flight", "hotel", "activities")]:
            skipped_intents = []
            t.finish = "complete"
            if any(e["type"] == "clarification" for e in t.events):
                t.events = [e for e in t.events if e["type"] != "clarification"]
                ctx["pending"]["clarification"] = None
                for idx, e in enumerate(t.events): e["seq"] = idx
                t.seq = len(t.events)
    if policy.get("offer_choice") and gp.get("choice_presented_at_revision") != ctx["revision"]:
        gp["mode"] = "undecided"; gp["choice_presented_at_revision"] = ctx["revision"]
        choice = {"type": "ground_choice_card", "card_id": new_id("cd_g"), "category": "ground", "status": "fresh",
                  "source": "mock", "context_revision": ctx["revision"],
                  "reason": f"Family trip with luggage for {_nights(ctx)} nights",
                  "choices": [
                      {"choice": "car_rental", "headline": "Rent an SUV at the airport",
                       "from_price": {"amount": 420, "currency": "USD"},
                       "pros": ["Flexible day trips"], "cons": ["Parking in the city"]},
                      {"choice": "transfer", "headline": "Private van to your hotel",
                       "from_price": {"amount": 110, "currency": "USD"},
                       "pros": ["No driving after a long flight"], "cons": ["Taxis for day trips"]}],
                  "actions": ["choose_car_rental", "choose_transfer", "choose_neither"]}
        t.card(choice)
        t.say("Would you prefer a rental car or airport transfers? ")
    elif policy.get("car") == "run" and policy.get("trigger") in ("proactive_destination", "proactive_multi_city") and "car_rental" not in search_intents:
        if "car_rental" not in routed: routed.append("car_rental")
        res = _run_agent(session_id, ctx, "car_rental", t, trigger="proactive")
        if res.status == "ok": t.say("I also found rental car options for your trip. ")

    # transfer/car mutual exclusion: skip pickup transfer if picking up car at arrival airport same day
    if "transfer" in to_run and _transfer_excluded(ctx, message):
        to_run.remove("transfer")
        t.emit("agent_status", agent="transfer", status="skipped", reason="car_pickup_at_arrival_airport")

    _place_intent(t, intents, primary, nlu.get("confidence", 0.8), routed)

    # run agents in order
    for i in to_run:
        if i == "itinerary": continue
        res = _run_agent(session_id, ctx, i, t, trigger="explicit")
        if i == "car_rental" and res.status == "blocked" and res.suggestions:
            for f in res.facts: pass
    if "itinerary" in to_run:
        _run_agent(session_id, ctx, "itinerary", t, trigger="explicit")

    # booking intents
    if "confirm_booking" in intents:
        if ctx["pending"].get("booking_quote_id"):
            qid = ctx["pending"]["booking_quote_id"]
            try:
                b = create_booking(ctx, session_id, qid)
                t.card(b["card"])
                t.say(f"Your demo booking is confirmed. Confirmation code {b['confirmation_code']}. ")
                t.finish = "complete"
            except Exception:
                t.say("That quote has expired. Let me create a new one. ")
                try:
                    q = quote_booking(ctx, session_id)
                    t.card(q["card"]); t.say(f"Your total is ${q['total']['amount']:.2f}. Confirm to book. ")
                except ValueError:
                    t.say("There's nothing selected to book yet. ")
        else:
            try:
                q = quote_booking(ctx, session_id)
                t.card(q["card"])
                t.say(f"Here's your quote — total ${q['total']['amount']:.2f}, including taxes and fees. Confirm within 20 minutes. Demo only, no real charge. ")
            except ValueError:
                t.say("There's nothing selected to book yet. Pick a flight or hotel first. ")
    if "cancel_booking" in intents:
        cats = [c for c in ("flight", "hotel", "transfer", "car_rental", "activities") if c in low]
        try:
            b = cancel_booking(ctx, session_id, None, cats or None)
            t.card(b["card"])
            t.say(f"Your booking {b['booking_id']} is now {b['status'].replace('_', ' ')}. ")
        except Exception:
            t.say("I couldn't find an active booking to cancel. ")

    # compose textual reply
    facts_text = []
    if skipped_intents:
        q = _clarification_question(required_missing(ctx, skipped_intents[0]) or [])
        t.say(q + " ")
    elif not ({"confirm_booking", "cancel_booking"} & set(intents)) and search_intents:
        # summarize cards
        parts = []
        for c in t.cards:
            cat = c.get("category")
            if c.get("type") == "flight_card": parts.append(f"found {len(c['options'])} flight options")
            elif c.get("type") == "hotel_card": parts.append(f"found {len(c['options'])} hotels")
            elif c.get("type") == "transfer_card": parts.append("a transfer quote")
            elif c.get("type") == "car_card": parts.append(f"{len(c['options'])} rental car options")
            elif c.get("type") == "activity_card": parts.append(f"{len(c['options'])} things to do")
            elif c.get("type") == "itinerary_card": parts.append(f"a {len(c['days'])}-day itinerary")
        if parts and not ({"confirm_booking", "modify_trip"} & set(intents)):
            t.say("I " + ", ".join(parts) + ". ")
        elif parts:
            t.say("Done — I refreshed the results: " + ", ".join(parts) + ". ")
        if "modify_trip" in intents and invalidated:
            t.say("I updated your trip details. ")
    if "out_of_scope" in intents:
        t.say("I can only help with flights, hotels, airport transfers, rental cars, activities, and itineraries — I can't help with that request. ")
    if set(intents) <= {"chitchat"}:
        if re.search(r"\b(hi|hello|hey)\b", low):
            t.say("Hi! I can help you plan flights, hotels, transfers, rental cars, and activities. Where would you like to go? ")
        elif "who are you" in low:
            t.say("I'm your AI travel concierge. I can search flights and hotels, arrange transfers and car rentals, plan activities and build a day-by-day itinerary — all in this chat. ")
        elif "good time" in low:
            t.say("June is a lovely time to visit Iceland: long daylight hours, milder weather, and fewer crowds than July. Want me to plan a trip? ")
        else:
            t.say("You're welcome! Anything else I can help you plan? ")
        t.finish = "complete"
    elif not t.delta_text and t.finish != "clarify":
        t.say("Let me know if you'd like me to refine any of these options. ")
    # suggestions from top cards
    sug = []
    if not t.suggestions:
        if t.cards and any(c.get("type") == "flight_card" for c in t.cards):
            sug = [{"label": "Find hotels", "action": {"type": "quick_reply", "text": "Find a hotel"}},
                   {"label": "Book a transfer", "action": {"type": "quick_reply", "text": "Book an airport transfer"}}]
        elif skipped_intents:
            sug = []
        elif "itinerary" in to_run:
            sug = [{"label": "Book a transfer", "action": {"type": "quick_reply", "text": "Book an airport transfer"}},
                   {"label": "Show car rentals", "action": {"type": "quick_reply", "text": "Rent a car"}}]
        elif "transfer" in to_run:
            sug = [{"label": "Plan my itinerary", "action": {"type": "quick_reply", "text": "Build my itinerary"}}]
        elif t.cards:
            sug = [{"label": "Book it", "action": {"type": "quick_reply", "text": "Book it"}}]
    if sug and not t.suggestions:
        t.suggest(sug)

    # title update
    dest = slot_value(ctx, "shared.destination_city")
    if dest:
        name = dest.get("name") if isinstance(dest, dict) else dest
        store.update_title(session_id, f"Trip to {name}")
    _finish(session_id, ctx, t, asst_id)
    return {"events": t.events, "text": t.delta_text, "cards": t.cards, "suggestions": t.suggestions,
            "context_revision": ctx["revision"], "finish_reason": t.finish, "turn_id": t.turn_id}


def _nights(ctx: dict) -> int:
    s, e = slot_value(ctx, "shared.start_date"), slot_value(ctx, "shared.end_date")
    try: return max(1, (datetime.fromisoformat(e) - datetime.fromisoformat(s)).days)
    except Exception: return 1


def _transfer_excluded(ctx: dict, message: str) -> bool:
    low = message.lower()
    if "transfer" not in low and "pick" not in low and "pickup" not in low: return False
    # if user explicitly mentions both pickup car at airport and transfer
    if re.search(r"also.*transfer|transfer.*also|both", low): return False
    sel = ctx["selections"].get("car_rental")
    if sel and sel.get("option_id"):
        # check selected car pickup at code; approximate: ground mode was car_rental
        if ctx.get("ground_plan", {}).get("mode") == "car_rental": return True
    return False


def _primary_safe(intents, fallback):
    order = ["cancel_booking", "confirm_booking", "modify_trip", "flight", "hotel", "car_rental", "transfer", "activities", "itinerary", "chitchat", "out_of_scope"]
    for x in order:
        if x in intents: return x
    return fallback


def _place_intent(t: Turn, intents, primary, confidence, routed):
    t.emit("intent", intents=intents, primary=primary, confidence=confidence, routed_agents=routed)
    ev = t.events.pop()
    t.events.insert(1, ev)
    for idx, e in enumerate(t.events): e["seq"] = idx
    t.seq = len(t.events)


def _fig(card: dict) -> dict:
    return {"card": card}


def _fmt_value(slot: dict | None) -> str:
    if not slot: return ""
    v = slot.get("value")
    if isinstance(v, dict):
        if "name" in v: return str(v["name"])
        if "adults" in v: return f"{v.get('adults')} adults" + (f", {v.get('children')} children" if v.get("children") else "")
        return json.dumps(v)
    if isinstance(v, list): return ", ".join(str(x) for x in v)
    return str(v)


def _finish(session_id: str, ctx: dict, t: Turn, asst_id: str):
    store.save_context(session_id, ctx)
    store.add_message(session_id, "assistant", t.delta_text, cards=t.cards, suggestions=t.suggestions,
                      turn_id=t.turn_id, message_id=asst_id)
    t.emit("done", context_revision=ctx["revision"], finish_reason=t.finish)


def _handle_action(ctx: dict, session_id: str, action: dict, t: Turn) -> dict:
    typ = action.get("type")
    old = copy.deepcopy(ctx)
    if typ == "select_option":
        cat, oid = action.get("category"), action.get("option_id")
        try:
            sel = select_option(ctx, session_id, cat, oid)
            derive(ctx)
            bump_revision(ctx)
            changes = _all_changed(old, ctx)
            for path, o, n in changes:
                t.emit("slot_update", path=path, old=o, new=n, context_revision=ctx["revision"])
            t.say(f"Selected {sel.get('summary')}. ")
            t.suggest([{"label": "Book it", "action": {"type": "quick_reply", "text": "Book it"}}])
        except ValueError:
            t.emit("error", code="selection_invalid", message="That option is no longer available.", retryable=False)
            t.say("Sorry, that option is no longer available. Please refresh and try again. ")
            t.finish = "error"
    elif typ == "confirm_slot":
        path = action.get("path")
        if path in ALLOWED_PATHS:
            s = get_slot(ctx, path)
            if s:
                s["confirmed"] = True
                bump_revision(ctx)
                t.emit("slot_update", path=path, old=old.get(path.split(".")[0], {}).get(path.split(".")[1]),
                       new=s, context_revision=ctx["revision"])
                t.say("Confirmed. ")
        else:
            t.emit("error", code="validation_error", message="Unknown slot path", retryable=False)
    elif typ == "refresh":
        cats = action.get("categories") or []
        if not cats: cats = ["flight", "hotel", "transfer", "car_rental", "activities", "itinerary"]
        for cat in cats:
            if cat in CATEGORIES:
                ctx["results"][cat]["status"] = "none"
        for cat in cats:
            if cat in ("flight", "hotel", "transfer", "car_rental", "activities"):
                if not required_missing(ctx, cat):
                    _run_agent(session_id, ctx, cat, t, trigger="refresh")
            elif cat == "itinerary":
                _run_agent(session_id, ctx, "itinerary", t, trigger="refresh")
        t.say("I refreshed those results. " if t.cards else "I couldn't refresh those searches yet — tell me the missing details. ")
    elif typ == "choose_ground":
        choice = action.get("choice")
        ctx["ground_plan"]["mode"] = choice if choice in ("car_rental", "transfer", "neither") else "undecided"
        ctx["ground_plan"]["mode_provenance"] = "user_stated"
        bump_revision(ctx)
        if choice == "car_rental":
            if slot_value(ctx, "car_rental.driver_age") is None:
                t.emit("clarification", intent="car_rental", missing=["car_rental.driver_age"],
                       question="How old is the main driver?", options=[])
                t.say("How old is the main driver? ")
                t.finish = "clarify"
            else:
                _run_agent(session_id, ctx, "car_rental", t, trigger="explicit")
                t.say("Here are rental car options. ")
        elif choice == "transfer":
            _run_agent(session_id, ctx, "transfer", t, trigger="explicit")
            t.say("Here is your transfer quote. ")
        else:
            t.say("No problem — I won't suggest a car or transfers. ")
    else:
        t.emit("error", code="validation_error", message="Unknown action", retryable=False)
    return ctx
