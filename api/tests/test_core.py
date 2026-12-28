import json, os
from fastapi.testclient import TestClient
from app.main import app
from app import store
from app.policy import evaluate_policy, derive, invalidate
from app.models.context import empty_context, set_slot, make_slot
from app.nlu import extract_mock

client = TestClient(app)


def turn(sid, msg, action=None):
    body = {"v": 1, "session_id": sid, "message": msg}
    if action: body["action"] = action
    r = client.post("/api/v1/chat/stream", json=body)
    assert r.status_code == 200, r.text
    return [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]


def cards(events, typ):
    return [e["card"] for e in events if e["type"] == typ]


def test_health_mock_modes():
    r = client.get("/api/v1/health").json()
    assert r["status"] == "ok" and r["expedia_mode"] == "mock" and r["llm_mode"] == "mock"


def test_session_flow_and_flight_hotel_multi_intent():
    sid = client.post("/api/v1/sessions", json={"client_timezone": "America/Los_Angeles"}).json()["session_id"]
    msgs = client.get(f"/api/v1/sessions/{sid}/messages").json()["messages"]
    assert msgs and msgs[0]["role"] == "assistant"
    ev = turn(sid, "Find flights from SFO to Tokyo June 15-20 2025 and a 4-star hotel in Shinjuku for 2 adults.")
    types = [e["type"] for e in ev]
    assert "flight_card" in types and "hotel_card" in types
    assert types[0] == "ack" and types[-1] == "done"
    intents = next(e for e in ev if e["type"] == "intent")
    assert set(intents["intents"]) == {"flight", "hotel"}
    opts = cards(ev, "flight_card")[0]["options"]
    assert len(opts) >= 2
    ctx = store.get_context(sid)
    r = client.post(f"/api/v1/sessions/{sid}/selections", json={"base_revision": ctx["revision"], "category": "flight", "option_id": opts[0]["option_id"]})
    assert r.status_code == 200
    assert r.json()["trip_context"]["selections"]["flight"]["option_id"] == opts[0]["option_id"]
    # deterministic mock
    ev2 = turn(sid, "Find flights from SFO to Tokyo June 15-20 2025 and a 4-star hotel in Shinjuku for 2 adults.")
    assert [o["option_id"] for o in cards(ev2, "flight_card")[0]["options"]] == [o["option_id"] for o in opts]


def test_modification_invalidation_and_refresh():
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Flights from SFO to Tokyo on 2025-06-15, returning 2025-06-20, for two adults.")
    fid = cards(ev, "flight_card")[0]["options"][0]["option_id"]
    ctx = store.get_context(sid)
    client.post(f"/api/v1/sessions/{sid}/selections", json={"base_revision": ctx["revision"], "category": "flight", "option_id": fid})
    ev = turn(sid, "Find a 4-star hotel in Shinjuku")
    assert cards(ev, "hotel_card")
    # destination must not be overwritten by Shinjuku (area)
    assert store.get_context(sid)["shared"]["destination_city"]["value"]["name"] == "Tokyo"
    ev = turn(sid, "Change departure to 2025-06-16")
    inv = [e for e in ev if e["type"] == "invalidation"]
    assert inv and "flight" in inv[0]["categories"] and "flight" in inv[0]["selections_needing_reconfirm"]
    assert store.get_context(sid)["selections"]["flight"]["status"] == "needs_reconfirm"
    ctx = store.get_context(sid)
    assert ctx["shared"]["start_date"]["value"] == "2025-06-16"
    assert ctx["hotel"]["check_in"]["value"] == "2025-06-16"
    assert ctx["hotel"]["check_in"]["provenance"] == "inferred"
    # refresh action
    ev = turn(sid, "", {"type": "refresh", "categories": ["flight", "hotel"]})
    assert cards(ev, "flight_card") and cards(ev, "hotel_card")


def test_clarification_and_pending_resume():
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Find me a hotel.")
    clar = [e for e in ev if e["type"] == "clarification"]
    assert clar and "shared.destination_city" in clar[0]["missing"]
    assert ev[-1]["finish_reason"] == "clarify"
    ev = turn(sid, "Tokyo from 2025-06-15 to 2025-06-20")
    assert cards(ev, "hotel_card")


def test_policy_matrix_and_exclusion():
    def ctx_for(dest, start="2025-06-10", end="2025-06-16", children=0, lug=2):
        c = empty_context("s_test")
        set_slot(c, "shared.destination_city", make_slot({"name": dest, "iata_city": None}))
        set_slot(c, "shared.start_date", make_slot(start)); set_slot(c, "shared.end_date", make_slot(end))
        set_slot(c, "shared.party", make_slot({"adults": 2, "children": children, "luggage_count": lug}))
        return c
    assert evaluate_policy(ctx_for("Iceland"), {"flight"})["trigger"] == "proactive_destination"
    assert evaluate_policy(ctx_for("Tokyo"), {"flight"})["car"] == "skip"
    assert evaluate_policy(ctx_for("Tokyo"), {"car_rental"})["car"] == "run"
    assert evaluate_policy(ctx_for("Tokyo", children=2, lug=5), {"flight"})["car"] == "skip"
    o = evaluate_policy(ctx_for("Orlando", children=2, lug=5), {"hotel"})
    assert o["offer_choice"] and o["trigger"] == "offer_choice_family"
    c = ctx_for("Iceland"); set_slot(c, "car_rental.driver_age", make_slot(19))
    assert evaluate_policy(c, {"car_rental"})["suppression_reason"] == "driver_under_21"
    c = ctx_for("Iceland"); set_slot(c, "car_rental.has_license", make_slot(False))
    assert evaluate_policy(c, {"car_rental"})["car"] == "blocked"


def test_derivation_does_not_overwrite_user_stated():
    c = empty_context("s")
    set_slot(c, "shared.destination_city", make_slot({"name": "Tokyo", "iata_city": "HND"}))
    set_slot(c, "shared.start_date", make_slot("2025-06-15")); set_slot(c, "shared.end_date", make_slot("2025-06-20"))
    set_slot(c, "shared.party", make_slot({"adults": 3, "children": 0}))
    set_slot(c, "hotel.check_in", make_slot("2025-06-16", "user_stated"))
    set_slot(c, "hotel.room_count", make_slot(2, "user_stated"))
    derive(c)
    assert c["hotel"]["check_in"]["value"] == "2025-06-16"
    assert c["hotel"]["room_count"]["value"] == 2
    assert c["hotel"]["check_out"]["value"] == "2025-06-20"
    assert c["hotel"]["city"]["value"]["name"] == "Tokyo"


def test_ifl_and_underage_car_policy_in_chat():
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Can I rent a car if I'm 19?")
    txt = "".join(e["text"] for e in ev if e["type"] == "delta")
    assert "21" in txt and not cards(ev, "car_card")
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Plan a 10-day road trip around Iceland with flights from Boston, starting 2025-07-01.")
    assert cards(ev, "flight_card") and cards(ev, "car_card") and cards(ev, "itinerary_card")
    assert cards(ev, "car_card")[0]["notice"]
    assert len(cards(ev, "itinerary_card")[0]["days"]) == 10


def test_family_ground_choice_and_transit_suppression():
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "We're a family of 4 with 5 suitcases going to Orlando for 6 days from 2025-06-10 to 2025-06-16 — do we need a car or transfers?")
    assert cards(ev, "ground_choice_card")
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Family of four with lots of luggage going to Tokyo for a week — flights and hotel from SFO, 2025-06-15 to 2025-06-22.")
    assert cards(ev, "flight_card") and cards(ev, "hotel_card")
    assert not cards(ev, "car_card") and not cards(ev, "ground_choice_card")


def test_booking_quote_confirm_cancel_and_decline():
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Flights from SFO to Tokyo on 2025-06-15, returning 2025-06-20, for two adults.")
    oid = cards(ev, "flight_card")[0]["options"][0]["option_id"]
    ctx = store.get_context(sid)
    client.post(f"/api/v1/sessions/{sid}/selections", json={"base_revision": ctx["revision"], "category": "flight", "option_id": oid})
    ev = turn(sid, "Book it")
    q = cards(ev, "booking_card")
    assert q and q[0]["state"] == "quote" and q[0]["is_simulated"]
    qid = q[0]["quote_id"]
    r = client.post(f"/api/v1/sessions/{sid}/bookings", json={"quote_id": qid, "payment": {"method": "mock_card", "card_last4": "0002"}})
    assert r.status_code == 402
    r = client.post(f"/api/v1/sessions/{sid}/bookings", json={"quote_id": qid, "traveler": {"first_name": "Alex"}, "payment": {"method": "mock_card", "card_last4": "4242"}, "idempotency_key": "k1"})
    assert r.status_code == 201 and r.json()["status"] == "confirmed" and r.json()["is_simulated"]
    bid = r.json()["booking_id"]
    r = client.post(f"/api/v1/sessions/{sid}/bookings/{bid}/cancel", json={"categories": ["flight"]})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"


def test_context_patch_revision_conflict_and_confirm():
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    turn(sid, "Flights from SFO to Tokyo on 2025-06-15, returning 2025-06-20, for two adults.")
    ctx = store.get_context(sid)
    r = client.patch(f"/api/v1/sessions/{sid}/context", json={"v": 1, "base_revision": 999, "ops": []})
    assert r.status_code == 409 and r.json()["error"]["code"] == "revision_conflict"
    r = client.patch(f"/api/v1/sessions/{sid}/context", json={"v": 1, "base_revision": ctx["revision"], "ops": [{"op": "set", "path": "hotel.area", "value": "Shinjuku"}]})
    assert r.status_code == 200
    new = r.json()["trip_context"]
    assert new["hotel"]["area"]["value"] == "Shinjuku" and new["revision"] == ctx["revision"] + 1
    r = client.patch(f"/api/v1/sessions/{sid}/context", json={"v": 1, "base_revision": new["revision"], "ops": [{"op": "set", "path": "bad.path", "value": 1}]})
    assert r.status_code == 422



def test_booking_idempotency_returns_same_booking():
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Flights from SFO to Tokyo on 2025-06-15, returning 2025-06-20, for two adults.")
    oid = cards(ev, "flight_card")[0]["options"][0]["option_id"]
    ctx = store.get_context(sid)
    client.post(f"/api/v1/sessions/{sid}/selections", json={"base_revision": ctx["revision"], "category": "flight", "option_id": oid})
    ev = turn(sid, "Book it")
    qid = cards(ev, "booking_card")[0]["quote_id"]
    body = {"v": 1, "quote_id": qid, "traveler": {"first_name": "Alex"}, "payment": {"method": "mock_card", "card_last4": "4242"}, "idempotency_key": "same-key-1"}
    r1 = client.post(f"/api/v1/sessions/{sid}/bookings", json=body)
    r2 = client.post(f"/api/v1/sessions/{sid}/bookings", json=body)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["booking_id"] == r2.json()["booking_id"]
    assert len(store.get_context(sid)["bookings"]) == 1


def test_cors_allows_localhost_and_loopback_frontend():
    for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
        r = client.options("/api/v1/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
        assert r.headers.get("access-control-allow-origin") == origin, (origin, dict(r.headers))


def test_trip_context_validates_against_schema_after_flow():
    import json as _json, jsonschema
    from pathlib import Path
    schema = _json.load(open(Path(__file__).resolve().parents[2] / "docs" / "trip-context.schema.json"))
    sid = client.post("/api/v1/sessions", json={}).json()["session_id"]
    ev = turn(sid, "Find flights from SFO to Tokyo June 15-20 2025 and a 4-star hotel in Shinjuku for 2 adults.")
    f_oid = cards(ev, "flight_card")[0]["options"][0]["option_id"]
    h_oid = cards(ev, "hotel_card")[0]["options"][0]["option_id"]
    ctx = store.get_context(sid)
    client.post(f"/api/v1/sessions/{sid}/selections", json={"base_revision": ctx["revision"], "category": "flight", "option_id": f_oid})
    ctx = store.get_context(sid)
    client.post(f"/api/v1/sessions/{sid}/selections", json={"base_revision": ctx["revision"], "category": "hotel", "option_id": h_oid})
    jsonschema.validate(store.get_context(sid), schema)
    ev = turn(sid, "Book it")
    qid = cards(ev, "booking_card")[0]["quote_id"]
    client.post(f"/api/v1/sessions/{sid}/bookings", json={"quote_id": qid, "payment": {"method": "mock_card", "card_last4": "4242"}})
    jsonschema.validate(store.get_context(sid), schema)


def test_live_nlu_validation_retries_with_feedback(monkeypatch):
    from app import nlu
    from app.config import get_settings
    calls = []
    class FakeResp:
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): pass
        def json(self): return self.payload
    valid = {"intents": ["flight"], "confidence": 0.9, "slots": {"shared.origin_city": "SFO", "shared.destination_city": "Tokyo", "shared.start_date": "2025-06-15", "shared.end_date": "2025-06-20"}}
    bad = {"intents": ["flight", "bogus"], "slots": {"shared.bad_path": 1}}
    def fake_post(url, json, headers, timeout):
        calls.append(json)
        args = bad if len(calls) == 1 else valid
        return FakeResp({"choices": [{"message": {"tool_calls": [{"function": {"arguments": _dumps(args)}}]}}]})
    from json import dumps as _dumps
    monkeypatch.setattr(nlu.httpx, "post", fake_post)
    s = get_settings()
    s.llm_mode, s.deepseek_api_key = "live", "test-key"
    monkeypatch.setattr(nlu, "get_settings", lambda: s)
    out = nlu.route_and_extract("Flights from SFO to Tokyo on 2025-06-15 returning 2025-06-20", {})
    assert out["intents"] == ["flight"] and len(calls) == 2
    assert "failed validation" in str(calls[1]["messages"])


def test_nlu_extracts_key_intents():
    assert set(extract_mock("Find flights from SFO to Tokyo June 15-20 2025 and a 4-star hotel in Shinjuku for 2 adults.", {})["intents"]) == {"flight", "hotel"}
    assert extract_mock("Book it.", {})["intents"] == ["confirm_booking"]
    assert extract_mock("Cancel my booking.", {})["intents"] == ["cancel_booking"]
    assert extract_mock("Let's book a train ticket from Paris to Amsterdam.", {})["intents"] == ["out_of_scope"]
    assert set(extract_mock("Actually, make it a one-way flight and search again.", {})["intents"]) == {"flight", "modify_trip"}
