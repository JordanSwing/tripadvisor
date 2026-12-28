# API Contract — v1

Base URL: `{API_BASE}/api/v1`. All JSON bodies are UTF-8. Every request and response body and every SSE event `data` payload includes `"v": 1`. Breaking changes bump to `/api/v2` and `"v": 2`.

Common error body (all non-2xx):

```json
{ "v": 1, "error": { "code": "session_not_found", "message": "Session not found", "details": null, "retryable": false } }
```

Error codes: `validation_error` (422), `session_not_found` (404), `revision_conflict` (409), `selection_invalid` (409), `booking_not_found` (404), `upstream_unavailable` (502), `rate_limited` (429), `internal` (500).

Shared types used below:
- `Money` = `{ "amount": number, "currency": "USD" }`
- `TripContext` = see `trip-context.schema.json`
- `Card` = one of the card payloads in §8 (same shape as the SSE card event `data.card`)

---

## 1. Health

### `GET /api/v1/health`
```json
{ "v": 1, "status": "ok", "version": "0.1.0", "expedia_mode": "mock", "llm_mode": "live", "db": "ok", "time": "2025-05-01T10:00:00Z" }
```
`expedia_mode` reports the **effective** mode (it is `mock` if live is configured without a key).

## 2. Sessions

### `POST /api/v1/sessions`
Request:
```json
{ "v": 1, "user_id": "u_demo_1", "client_timezone": "America/Los_Angeles", "locale": "en-US" }
```
All fields are optional. `user_id` links the L3 profile.

Response `201`:
```json
{
  "v": 1,
  "session_id": "s_01HZX3K9Q2",
  "created_at": "2025-05-01T10:00:00Z",
  "trip_context": { "v": 1, "session_id": "s_01HZX3K9Q2", "revision": 0, "...": "..." },
  "greeting": { "message_id": "m_0001", "role": "assistant", "text": "Hi! Where would you like to go?" ,
                "suggestions": ["Plan a weekend in Tokyo", "Road trip in Iceland", "Family beach holiday"] }
}
```

### `GET /api/v1/sessions/{session_id}`
```json
{ "v": 1, "session_id": "s_01HZX3K9Q2", "created_at": "...", "updated_at": "...", "title": "Tokyo, Jun 15–20", "message_count": 8 }
```

### `GET /api/v1/sessions/{session_id}/messages?limit=50&before=m_0040`
```json
{
  "v": 1,
  "messages": [
    { "message_id": "m_0001", "role": "assistant", "text": "Hi! ...", "cards": [], "created_at": "..." },
    { "message_id": "m_0002", "role": "user", "text": "Flights SFO to Tokyo Jun 15-20 for 2", "cards": [], "created_at": "..." },
    { "message_id": "m_0003", "role": "assistant", "text": "Here are 3 options...", "cards": [ { "type": "flight_card", "...": "..." } ], "created_at": "..." }
  ],
  "has_more": false
}
```

### `DELETE /api/v1/sessions/{session_id}` → `204`

## 3. Chat (SSE)

### `POST /api/v1/chat/stream`
Request headers: `Content-Type: application/json`, `Accept: text/event-stream`.

```json
{
  "v": 1,
  "session_id": "s_01HZX3K9Q2",
  "client_message_id": "c_7f3a",
  "message": "Change departure to the 16th and find a hotel in Shinjuku",
  "action": null
}
```

`action` (optional) carries structured UI actions instead of free text, so card buttons don't go through the NLU:

```json
{ "type": "select_option", "category": "flight", "option_id": "fl_8c21" }
{ "type": "confirm_slot", "path": "hotel.check_in" }
{ "type": "refresh", "categories": ["flight", "hotel"] }
{ "type": "choose_ground", "choice": "car_rental" }          // or "transfer" | "neither"
{ "type": "quick_reply", "text": "Refresh all" }
```
When `action` is present, `message` may be empty.

Response: `200 text/event-stream`. Each event uses the format:
```
id: <turn_id>:<seq>
event: <event_name>
data: <json on one line>

```
A heartbeat comment `: ping` is sent every 15 s. The client must handle events in `seq` order. Unknown event names must be ignored (forward compatibility).

The client uses `fetch` + `ReadableStream`, not `EventSource`, because the request is a POST. There is no `Last-Event-ID` resume in v1. If the connection drops, the client reloads `/context` and `/messages`.

Idempotency: re-sending the same `client_message_id` within 10 min returns a `409` with code `duplicate_message`, plus the `message_id` of the original.

### 3.1 SSE event union

All events share an envelope in `data`:
```json
{ "v": 1, "turn_id": "t_0007", "seq": 3, "type": "<event_name>", "...payload": "..." }
```

| `event` | When | Payload fields |
|---|---|---|
| `ack` | first | `message_id`, `assistant_message_id` |
| `intent` | after NLU | `intents[]`, `primary`, `confidence`, `routed_agents[]` |
| `slot_update` | per slot change | `path`, `old`, `new` (slot wrapper), `context_revision` |
| `invalidation` | if results went stale | `categories[]`, `reason`, `selections_needing_reconfirm[]`, `bookings_affected[]` |
| `clarification` | when required slots are missing / ambiguous | `intent`, `missing[]`, `question`, `options[]?` |
| `agent_status` | agent start/finish | `agent`, `status` (`running\|done\|error\|skipped`), `ms?`, `reason?` |
| `delta` | streamed reply text | `text` |
| `flight_card` | flight results | `card` |
| `hotel_card` | hotel results | `card` |
| `transfer_card` | transfer quotes | `card` |
| `car_card` | rental car results | `card` |
| `activity_card` | activity results | `card` |
| `itinerary_card` | itinerary | `card` |
| `ground_choice_card` | car vs transfer choice | `card` |
| `booking_card` | booking quote / confirmation / cancellation | `card` |
| `suggestions` | end of reply | `items[]` |
| `error` | any error | `code`, `message`, `retryable`, `agent?` |
| `done` | always last | `context_revision`, `finish_reason` (`complete\|clarify\|error`), `usage?` |

### 3.2 Concrete examples (in order for one turn)

```
event: ack
data: {"v":1,"turn_id":"t_0007","seq":0,"type":"ack","message_id":"m_0013","assistant_message_id":"m_0014"}

event: intent
data: {"v":1,"turn_id":"t_0007","seq":1,"type":"intent","intents":["modify_trip","hotel"],"primary":"modify_trip","confidence":0.93,"routed_agents":["hotel"]}

event: slot_update
data: {"v":1,"turn_id":"t_0007","seq":2,"type":"slot_update","path":"shared.start_date","old":{"value":"2025-06-15","provenance":"user_stated","confirmed":true},"new":{"value":"2025-06-16","provenance":"user_stated","confirmed":true,"source":"turn:7","updated_at":"2025-05-01T10:05:00Z","derived_from":null},"context_revision":12}

event: slot_update
data: {"v":1,"turn_id":"t_0007","seq":3,"type":"slot_update","path":"hotel.check_in","old":{"value":"2025-06-15","provenance":"inferred","confirmed":false},"new":{"value":"2025-06-16","provenance":"inferred","confirmed":false,"source":"derivation","updated_at":"2025-05-01T10:05:00Z","derived_from":["shared.start_date"]},"context_revision":12}

event: slot_update
data: {"v":1,"turn_id":"t_0007","seq":4,"type":"slot_update","path":"hotel.area","old":null,"new":{"value":"Shinjuku","provenance":"user_stated","confirmed":true,"source":"turn:7","updated_at":"2025-05-01T10:05:00Z","derived_from":null},"context_revision":12}

event: invalidation
data: {"v":1,"turn_id":"t_0007","seq":5,"type":"invalidation","categories":["flight","hotel","itinerary"],"reason":"shared.start_date changed 2025-06-15 → 2025-06-16","selections_needing_reconfirm":["flight"],"bookings_affected":[]}

event: agent_status
data: {"v":1,"turn_id":"t_0007","seq":6,"type":"agent_status","agent":"hotel","status":"running"}

event: hotel_card
data: {"v":1,"turn_id":"t_0007","seq":7,"type":"hotel_card","card":{"card_id":"cd_h_19","category":"hotel","status":"fresh","source":"mock","query_summary":"Tokyo · Shinjuku · Jun 16–20 · 2 adults · 1 room","options":[{"option_id":"ht_5521","name":"Hotel Gracery Shinjuku","star_rating":4,"guest_rating":8.6,"review_count":3120,"area":"Shinjuku","address":"1-19-1 Kabukicho, Shinjuku, Tokyo","image_url":"https://images.example/ht_5521.jpg","room_type":"Standard Double","price_per_night":{"amount":182,"currency":"USD"},"total_price":{"amount":728,"currency":"USD"},"nights":4,"free_cancellation":true,"amenities":["wifi","breakfast_available"],"deeplink":"https://www.expedia.com/h5521","badges":["Best value"]}],"actions":["select","more","refresh"]}}

event: agent_status
data: {"v":1,"turn_id":"t_0007","seq":8,"type":"agent_status","agent":"hotel","status":"done","ms":412}

event: delta
data: {"v":1,"turn_id":"t_0007","seq":9,"type":"delta","text":"I moved your departure to Jun 16. "}

event: delta
data: {"v":1,"turn_id":"t_0007","seq":10,"type":"delta","text":"Here are hotels in Shinjuku. Your flight results are out of date; refresh them?"}

event: suggestions
data: {"v":1,"turn_id":"t_0007","seq":11,"type":"suggestions","items":[{"label":"Refresh flights","action":{"type":"refresh","categories":["flight"]}},{"label":"Not now","action":{"type":"quick_reply","text":"Not now"}}]}

event: done
data: {"v":1,"turn_id":"t_0007","seq":12,"type":"done","context_revision":12,"finish_reason":"complete","usage":{"prompt_tokens":2140,"completion_tokens":96}}
```

Clarification:
```
event: clarification
data: {"v":1,"turn_id":"t_0002","seq":2,"type":"clarification","intent":"flight","missing":["shared.origin_city","shared.start_date"],"question":"Where are you flying from, and on what date?","options":[]}
```

Clarification with options (ambiguity):
```
event: clarification
data: {"v":1,"turn_id":"t_0003","seq":2,"type":"clarification","intent":"flight","missing":["shared.destination_city"],"question":"Which Portland do you mean?","options":[{"label":"Portland, Oregon (PDX)","value":"PDX"},{"label":"Portland, Maine (PWM)","value":"PWM"}]}
```

Error:
```
event: error
data: {"v":1,"turn_id":"t_0009","seq":4,"type":"error","code":"upstream_unavailable","message":"Flight search is temporarily unavailable. Showing sample results.","retryable":true,"agent":"flight"}
```

Skipped agent (policy):
```
event: agent_status
data: {"v":1,"turn_id":"t_0010","seq":5,"type":"agent_status","agent":"transfer","status":"skipped","reason":"car_pickup_at_arrival_airport"}
```

## 4. Trip context

### `GET /api/v1/sessions/{session_id}/context`
```json
{ "v": 1, "trip_context": { "v": 1, "session_id": "s_01HZX3K9Q2", "revision": 12, "shared": { "...": "..." }, "flight": { "...": "..." } } }
```

### `PATCH /api/v1/sessions/{session_id}/context`
Used by the trip panel to edit or confirm slots. The `If-Match` header or the body field `base_revision` is required for optimistic concurrency.

Request:
```json
{
  "v": 1,
  "base_revision": 12,
  "ops": [
    { "op": "set", "path": "shared.end_date", "value": "2025-06-21" },
    { "op": "confirm", "path": "hotel.check_in" },
    { "op": "clear", "path": "hotel.area" }
  ]
}
```
- `set` → provenance `user_stated`, `confirmed: true`, `source: "ui"`.
- `confirm` → keeps value/provenance, sets `confirmed: true`.
- `clear` → removes the user value. The derivation engine may refill it as `inferred`/`default`.
- Allowed `path` values are the slot paths listed in `intent-taxonomy.md` §5. Other paths → `422`.

Response `200`:
```json
{
  "v": 1,
  "trip_context": { "v": 1, "revision": 13, "...": "..." },
  "changes": [ { "path": "shared.end_date", "old": "2025-06-20", "new": "2025-06-21" }, { "path": "hotel.check_out", "old": "2025-06-20", "new": "2025-06-21" } ],
  "invalidated": ["flight", "hotel", "car_rental", "itinerary"],
  "follow_up_prompt": "Your return date changed. Refresh flights and hotels?"
}
```
`409 revision_conflict` returns the current `trip_context` in `error.details`.

The client shows `follow_up_prompt` as an assistant-style chip. Tapping it sends a chat `action` of type `refresh`.

## 5. Selections

### `POST /api/v1/sessions/{session_id}/selections`
Equivalent to the chat action `select_option`, for non-chat UI.
```json
{ "v": 1, "base_revision": 13, "category": "flight", "option_id": "fl_8c21" }
```
Response `200`: `{ "v": 1, "trip_context": { ... }, "changes": [ ... ], "invalidated": [] }`. If the option is not in the latest non-stale results → `409 selection_invalid`.

## 6. Bookings (simulated)

### `POST /api/v1/sessions/{session_id}/bookings/quote`
```json
{ "v": 1, "base_revision": 14, "categories": ["flight", "hotel", "transfer"] }
```
Omit `categories` to use all current selections. Response `200`:
```json
{
  "v": 1,
  "quote_id": "q_33a1",
  "expires_at": "2025-05-01T10:25:00Z",
  "items": [
    { "category": "flight", "option_id": "fl_8c21", "title": "SFO → HND · UA 837 · Jun 16", "price": { "amount": 1640, "currency": "USD" } },
    { "category": "hotel", "option_id": "ht_5521", "title": "Hotel Gracery Shinjuku · 4 nights", "price": { "amount": 728, "currency": "USD" } },
    { "category": "transfer", "option_id": "tr_0042", "title": "Private sedan HND → hotel · Jun 17 15:30", "price": { "amount": 95, "currency": "USD" } }
  ],
  "taxes_fees": { "amount": 142.3, "currency": "USD" },
  "total": { "amount": 2605.3, "currency": "USD" },
  "warnings": [],
  "card": { "type": "booking_card", "...": "see §8.7 (state=quote)" }
}
```
Errors: `409 selection_invalid` if any selection is `needs_reconfirm` or stale.

### `POST /api/v1/sessions/{session_id}/bookings`
```json
{
  "v": 1,
  "quote_id": "q_33a1",
  "traveler": { "first_name": "Alex", "last_name": "Kim", "email": "alex@example.com", "phone": "+14155550100" },
  "payment": { "method": "mock_card", "card_last4": "4242" },
  "idempotency_key": "b_9e7d"
}
```
Response `201`:
```json
{
  "v": 1,
  "booking_id": "bk_7Q2M9",
  "status": "confirmed",
  "confirmation_code": "DEMO-7Q2M9",
  "items": [ { "category": "flight", "option_id": "fl_8c21", "status": "confirmed", "reference": "DEMO-FL-1J8K" } ],
  "total": { "amount": 2605.3, "currency": "USD" },
  "is_simulated": true,
  "card": { "type": "booking_card", "...": "state=confirmed" }
}
```
Mock payment rules: `card_last4 = "0002"` → `402 payment_declined` (for testing). An expired quote → `409 quote_expired`.

### `GET /api/v1/sessions/{session_id}/bookings` → `{ "v": 1, "bookings": [ ...booking objects ] }`

### `POST /api/v1/sessions/{session_id}/bookings/{booking_id}/cancel`
```json
{ "v": 1, "categories": ["transfer"], "reason": "user_request" }
```
Omit `categories` to cancel all. Response `200`: the booking object with `status: "cancelled" | "partially_cancelled"`, plus a `card` (booking_card, state=cancelled).

Chat equivalents: the `confirm_booking` and `cancel_booking` intents. The orchestrator calls the same services and emits a `booking_card`. Chat-driven booking always shows a `quote` card first. The booking is only created after an explicit confirmation turn, or after the user taps the card button (which calls the REST endpoint).

## 7. Profile

### `GET /api/v1/profiles/{user_id}` / `PUT /api/v1/profiles/{user_id}`
```json
{
  "v": 1,
  "user_id": "u_demo_1",
  "preferences": {
    "home_airport": "SFO", "cabin": "economy", "nonstop_only": false,
    "hotel_min_stars": 4, "drives": true, "driver_age": 34,
    "interests": ["food", "museums"], "pace": "moderate", "budget_level": "mid"
  },
  "updated_at": "..."
}
```

## 8. Card payloads

Every card has a common header:
```json
{ "type": "flight_card", "card_id": "cd_f_12", "category": "flight", "status": "fresh", "source": "mock", "query_summary": "SFO → TYO · Jun 16–20 · 2 adults · economy", "generated_at": "2025-05-01T10:05:01Z", "context_revision": 12, "options": [], "actions": ["select","more","refresh"], "notice": null }
```
`status`: `fresh | stale`. `source`: `mock | live | mock_fallback`. The UI greys out a stale card and shows a "Needs refresh" badge. A card is `stale` if `context_revision` < the category's `results.valid_from_revision`. The client marks it stale on the `invalidation` event.

### 8.1 flight_card option (`FlightOption`)
```json
{
  "option_id": "fl_8c21", "trip_type": "round_trip",
  "total_price": { "amount": 1640, "currency": "USD" }, "price_per_traveler": { "amount": 820, "currency": "USD" },
  "cabin": "economy", "refundable": false, "seats_left": 4,
  "legs": [
    { "direction": "outbound", "origin": "SFO", "destination": "HND", "departure": "2025-06-16T11:20:00-07:00", "arrival": "2025-06-17T14:45:00+09:00", "duration_minutes": 685, "stops": 0,
      "segments": [ { "carrier": "UA", "carrier_name": "United", "flight_number": "UA837", "origin": "SFO", "destination": "HND", "departure": "2025-06-16T11:20:00-07:00", "arrival": "2025-06-17T14:45:00+09:00", "aircraft": "B789" } ] },
    { "direction": "return", "origin": "HND", "destination": "SFO", "departure": "2025-06-20T17:00:00+09:00", "arrival": "2025-06-20T10:30:00-07:00", "duration_minutes": 570, "stops": 0, "segments": [ "..." ] }
  ],
  "badges": ["Nonstop", "Cheapest"], "deeplink": "https://www.expedia.com/..."
}
```

### 8.2 hotel_card option (`HotelOption`) — see example in §3.2.
Fields: `option_id, name, star_rating, guest_rating, review_count, area, address, lat, lng, image_url, room_type, price_per_night, total_price, nights, free_cancellation, amenities[], deeplink, badges[]`.

### 8.3 transfer_card option (`TransferOption`)
```json
{ "option_id": "tr_0042", "direction": "pickup", "vehicle_type": "sedan", "max_passengers": 3, "max_bags": 3,
  "from": { "type": "airport", "code": "HND", "label": "Haneda Airport T3" }, "to": { "type": "address", "label": "Hotel Gracery Shinjuku, 1-19-1 Kabukicho" },
  "pickup_time": "2025-06-17T15:30:00+09:00", "pickup_time_provenance": "inferred", "flight_number": "UA837",
  "duration_minutes": 45, "price": { "amount": 95, "currency": "USD" }, "provider": "DemoTransfers", "meet_and_greet": true, "free_cancellation_hours": 24 }
```

### 8.4 car_card option (`CarOption`)
```json
{ "option_id": "car_3310", "vendor": "Hertz", "car_class": "suv", "model_example": "Toyota RAV4 or similar", "seats": 5, "bags": 4, "transmission": "automatic", "fuel_policy": "full_to_full",
  "pickup": { "location": "KEF", "label": "Keflavík Airport", "datetime": "2025-07-02T16:00:00+00:00" },
  "dropoff": { "location": "KEF", "label": "Keflavík Airport", "datetime": "2025-07-09T07:00:00+00:00" },
  "total_price": { "amount": 742, "currency": "USD" }, "price_per_day": { "amount": 106, "currency": "USD" }, "unlimited_mileage": true, "free_cancellation": true,
  "min_driver_age": 21, "young_driver_fee": null, "deeplink": "https://www.expedia.com/..." }
```
The card header may include `"notice": "Suggested because Iceland is best explored by car."` when the card was proactively triggered.

### 8.5 activity_card option (`ActivityOption`)
```json
{ "option_id": "ac_771", "title": "Tsukiji Outer Market Food Tour", "category": "food", "duration_minutes": 180, "price": { "amount": 89, "currency": "USD" }, "rating": 4.8, "review_count": 1204, "image_url": "...", "location_label": "Tsukiji", "free_cancellation": true, "available_dates": ["2025-06-18","2025-06-19"], "deeplink": "..." }
```

### 8.6 itinerary_card
```json
{ "type": "itinerary_card", "card_id": "cd_i_3", "category": "itinerary", "status": "fresh", "source": "mock", "context_revision": 15, "query_summary": "Tokyo · 4 days · moderate pace",
  "days": [
    { "date": "2025-06-17", "title": "Arrival & Shinjuku", "items": [
      { "time": "14:45", "kind": "flight", "ref_option_id": "fl_8c21", "label": "Land at HND (UA837)" },
      { "time": "15:30", "kind": "transfer", "ref_option_id": "tr_0042", "label": "Private transfer to hotel" },
      { "time": "19:00", "kind": "free", "ref_option_id": null, "label": "Dinner in Omoide Yokocho" } ] }
  ],
  "actions": ["regenerate","adjust_pace"] }
```
`kind`: `flight | transfer | car_pickup | car_dropoff | hotel_checkin | hotel_checkout | activity | free | meal`.

### 8.7 booking_card
```json
{ "type": "booking_card", "card_id": "cd_b_1", "category": "booking", "state": "quote", "is_simulated": true,
  "quote_id": "q_33a1", "booking_id": null, "confirmation_code": null,
  "items": [ { "category": "flight", "title": "SFO → HND · UA837", "price": { "amount": 1640, "currency": "USD" }, "status": "pending" } ],
  "total": { "amount": 2605.3, "currency": "USD" }, "expires_at": "2025-05-01T10:25:00Z",
  "actions": ["confirm", "edit", "cancel"], "disclaimer": "Demo only. No real booking or charge is made." }
```
`state`: `quote | confirmed | cancelled | partially_cancelled | failed`.

### 8.8 ground_choice_card
Shown when the rules call for presenting car vs transfer (family / luggage / >3 days).
```json
{ "type": "ground_choice_card", "card_id": "cd_g_1", "category": "ground", "status": "fresh", "source": "mock", "context_revision": 9,
  "reason": "Family of 4 with luggage, 6-day trip",
  "choices": [
    { "choice": "car_rental", "headline": "Rent an SUV at the airport", "from_price": { "amount": 520, "currency": "USD" }, "pros": ["Flexible day trips"], "cons": ["Parking in city center"] },
    { "choice": "transfer", "headline": "Private van to your hotel", "from_price": { "amount": 110, "currency": "USD" }, "pros": ["No driving after a long flight"], "cons": ["Taxis for day trips"] }
  ],
  "actions": ["choose_car_rental", "choose_transfer", "choose_neither"] }
```
