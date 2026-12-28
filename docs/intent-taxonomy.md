# Intent Taxonomy, Slots, and Routing — v1

This document defines how the orchestrator interprets each user turn: which intents exist, how multiple intents combine, which sub-agent handles each, which slots each needs, and how it asks for clarification or handles modifications. Slot paths match `trip-context.schema.json`.

## 1. Intent labels

Intents are **multi-label**: one utterance can carry several. `primary` is the intent that drives the reply's opening sentence.

| Intent | Definition | Typical cues |
|---|---|---|
| `flight` | Search, compare, or select flights | "flights", "fly", "nonstop", "business class" |
| `hotel` | Search, compare, or select lodging | "hotel", "stay", "room", "Airbnb-style" |
| `transfer` | Airport ↔ address private/shared ground transport, booked in advance | "pick us up", "airport transfer", "ride to the hotel", "shuttle" |
| `car_rental` | Self-drive rental car | "rent a car", "car hire", "road trip", "we'll drive" |
| `activities` | Tours, tickets, experiences | "things to do", "tours", "tickets", "food tour" |
| `itinerary` | Build or adjust a day-by-day plan | "plan my days", "itinerary", "schedule", "what should we do each day" |
| `modify_trip` | Change an already-set slot or selection | "change", "move", "instead", "actually", "make it", "add a night" |
| `confirm_booking` | Commit to booking current selections | "book it", "confirm", "go ahead and reserve" |
| `cancel_booking` | Cancel a simulated booking (all or part) | "cancel my booking", "drop the transfer reservation" |
| `chitchat` | Greetings, thanks, small talk, questions about the assistant | "hi", "thanks", "who are you" |
| `out_of_scope` | Anything not travel-planning: coding, medical, legal, visas advice beyond general info, trains/cruises booking (not supported) | "write me a poem", "book a train" |

Notes:
- General destination questions ("Is June a good time for Iceland?") are answered as `chitchat` with travel knowledge. If they also contain planning cues, add the planning intent.
- Cancelling an **unbooked** selection ("forget the hotel") is `modify_trip`, not `cancel_booking`.
- A **decline** ("we won't drive", "no car") is `modify_trip` and sets `car_rental.drives=false` or clears car selection.

## 2. Multi-intent rules

1. Emit every intent with explicit evidence in the utterance. Do not add intents that only derivation or policy would trigger. For example, a flight search does not imply `hotel`. Proactive suggestions are the policy layer's job, not NLU's.
2. `modify_trip` co-occurs with the search intent that should re-run: "change to the 16th and show hotels" → `[modify_trip, hotel]`. With `modify_trip` alone, the API applies changes, invalidates, and offers a refresh.
3. `chitchat` is dropped when any other intent exists. The exception is pure greetings + intent ("Hi! flights to Rome" → `[flight]`).
4. `out_of_scope` is exclusive only if nothing else is in scope. "Book flights to Rome and write my essay" → `[flight, out_of_scope]`. The reply serves the flight part and declines the rest.
5. `confirm_booking` and `cancel_booking` never co-occur with search intents in the same dispatch. If they do, the API runs the modify/search part first and then asks for booking confirmation again.
6. Dispatch order inside a turn: `modify_trip` → (`flight`) → (`hotel`, `car_rental`, `transfer`, `activities` concurrently) → `itinerary` → booking. Flight runs first only when hotel/transfer/car slots derive from a *new* flight selection. Otherwise everything runs concurrently.
7. `primary` = first intent in this precedence: `cancel_booking` > `confirm_booking` > `modify_trip` > `flight` > `hotel` > `car_rental` > `transfer` > `activities` > `itinerary` > `chitchat` > `out_of_scope`.

## 3. Routing table

| Intent | Sub-agent(s) | Required slots before dispatch | Output events |
|---|---|---|---|
| `flight` | FlightAgent | `shared.origin_city`, `shared.destination_city`, `shared.start_date`; `shared.end_date` unless `flight.trip_type=one_way` | `flight_card` |
| `hotel` | HotelAgent | `hotel.city` (derived from destination), `hotel.check_in`, `hotel.check_out` | `hotel_card` |
| `transfer` | TransferAgent | `transfer.airport` (derivable), `transfer.address` or hotel selection or `hotel.area`, a date (`shared.start_date` for pickup) | `transfer_card` |
| `car_rental` | CarRentalAgent | `car_rental.pickup_location`, `pickup_datetime`, `dropoff_datetime` (all derivable), `car_rental.driver_age` | `car_card` |
| `activities` | ActivitiesAgent | `shared.destination_city` | `activity_card` |
| `itinerary` | ItineraryAgent | `shared.destination_city`, `shared.start_date`, `shared.end_date` | `itinerary_card` |
| `modify_trip` | Orchestrator (patch + invalidation) | target slot is identifiable | `slot_update`, `invalidation` |
| `confirm_booking` | BookingAgent | ≥1 non-stale selection | `booking_card` (quote, then confirmed) |
| `cancel_booking` | BookingAgent | an existing booking | `booking_card` (cancelled) |
| `chitchat` | Orchestrator compose only | — | `delta` |
| `out_of_scope` | Orchestrator compose only (polite decline + redirect) | — | `delta` |

Policy layer (after NLU, before dispatch) may **add** agents: CarRentalAgent (proactive trigger) or a `ground_choice_card`. It may also **skip** agents: transfer when a car is picked up at the arrival airport, car when driving is declined. Skips are reported with `agent_status: skipped` and a `reason`.

## 4. Slot extraction contract

### 4.1 What the NLU returns

The NLU only returns what the user **said** in this turn, normalized. It does not return derived values; the derivation engine handles those.

- Dates are resolved to ISO `YYYY-MM-DD` using `now` and `client_timezone` from the prompt. "the 16th" resolves to the next 16th after `now`, or to the 16th of the trip's month if a trip exists.
- Cities are returned as `{name, country_code?, iata_city?}`. Ambiguous names (Portland, Paris TX vs FR, Georgia, San Jose) are returned in `ambiguities`, not as a slot.
- Durations ("for 5 nights", "a week") are converted to an `end_date` only if `start_date` is known (in context or the same turn). Otherwise the API emits `duration_nights` and the orchestrator holds it in `pending`.
- Party: "me and my wife" → `{adults: 2, children: 0}`. "family of 4 with two kids" → `{adults: 2, children: 2}`. "solo" → `{adults: 1, children: 0}`.
- Budget: "under $2000" → `{max_total: {amount: 2000, currency: "USD"}, scope: "total_trip"}`. "cheap" → `{level: "budget"}`.
- Negations and declines become explicit values: "no layovers" → `flight.nonstop_only=true`. "I don't drive" → `car_rental.drives=false`.

### 4.2 Function schema (`route_and_extract`)

```json
{
  "name": "route_and_extract",
  "description": "Classify the user's turn into one or more travel intents and extract slots the user explicitly stated.",
  "parameters": {
    "type": "object",
    "required": ["intents", "slots"],
    "properties": {
      "intents": { "type": "array", "minItems": 1, "items": { "enum": ["flight","hotel","transfer","car_rental","activities","itinerary","modify_trip","confirm_booking","cancel_booking","chitchat","out_of_scope"] } },
      "confidence": { "type": "number", "minimum": 0, "maximum": 1 },
      "slots": { "type": "object", "description": "Flat map of slot path → value, e.g. {\"shared.start_date\": \"2025-06-16\"}. Only paths in the slot catalogue (§5)." },
      "clear_slots": { "type": "array", "items": { "type": "string" }, "description": "Slot paths the user asked to remove." },
      "selection_refs": { "type": "array", "items": { "type": "object", "properties": { "category": { "type": "string" }, "ordinal": { "type": "integer" }, "option_id": { "type": "string" }, "descriptor": { "type": "string" } } }, "description": "e.g. 'the second one', 'the cheaper hotel'." },
      "ambiguities": { "type": "array", "items": { "type": "object", "properties": { "path": { "type": "string" }, "candidates": { "type": "array", "items": { "type": "string" } } } } },
      "duration_nights": { "type": ["integer", "null"] },
      "cancel_scope": { "type": ["array", "null"], "items": { "type": "string" } }
    }
  }
}
```

### 4.3 Validation and retry

1. Parse tool arguments → Pydantic `NluResult`. Validators check enum membership, ISO dates, `end_date >= start_date`, slot path in catalogue, `adults ≥ 1`, and that the dates are not in the past.
2. On failure, the API re-prompts with `"Your previous tool call failed validation: <errors>. Call route_and_extract again."`, up to 2 retries.
3. Values that fail **semantic** checks become clarifications rather than retries. For example, end before start produces "Your return date is before departure. Did you mean Jul 2?"
4. If all retries fail, the API sets intents to `[chitchat]` and replies "Sorry, I didn't catch that. Could you rephrase?" No context change.

## 5. Slot catalogue per intent

S = shared, C = category-specific. **Req** = required before dispatch. **Derived** = can be filled by the derivation engine.

| Path | Type | Used by | Req | Derived from / default |
|---|---|---|---|---|
| `shared.origin_city` | place | flight | flight | profile `home_airport` (default) |
| `shared.destination_city` | place | all | flight, activities, itinerary | — |
| `shared.extra_destinations` | place[] | flight, car, itinerary | — | — |
| `shared.start_date` | date | all | flight, itinerary | — |
| `shared.end_date` | date | all | flight (round trip), itinerary | start + `duration_nights` |
| `shared.party` | {adults, children, child_ages, luggage_count} | all | — | default `{adults:1, children:0}` (shown as chip) |
| `shared.budget` | {level, max_total, scope} | ranking | — | profile |
| `shared.trip_style` | enum | policy | — | inferred from cues ("road trip") |
| `shared.flexible_dates` | bool | flight, hotel | — | false (default) |
| `flight.trip_type` | round_trip \| one_way \| multi_city | flight | — | default round_trip if end_date, else one_way |
| `flight.cabin` | enum | flight | — | profile / default economy |
| `flight.nonstop_only` | bool | flight | — | profile / default false |
| `flight.preferred_airlines` | string[] | flight | — | — |
| `flight.origin_airport` | IATA | flight | — | = origin_city airport |
| `flight.destination_airport` | IATA | flight | — | = destination_city airport |
| `flight.departure_time_pref` | enum | flight | — | default any |
| `hotel.city` | place | hotel | hotel | = destination (inferred) |
| `hotel.check_in` / `check_out` | date | hotel | hotel | = flight arrival / return dep., else shared dates |
| `hotel.area` | string | hotel, transfer | — | — |
| `hotel.room_type` | enum | hotel | — | default any |
| `hotel.room_count` | int | hotel | — | ceil(adults/2) (default) |
| `hotel.star_rating_min` | 1–5 | hotel | — | profile / budget level |
| `hotel.amenities` | string[] | hotel | — | profile / user stated |
| `transfer.direction` | pickup \| dropoff \| both | transfer | — | default pickup |
| `transfer.flight_number` | string | transfer | — | selected flight |
| `transfer.airport` | IATA | transfer | transfer | arrival airport |
| `transfer.address` | string | transfer | transfer | selected hotel address, else hotel.area |
| `transfer.pickup_time` | datetime | transfer | — | arrival + 45 min intl / +30 domestic |
| `transfer.vehicle_type` | enum | transfer | — | by party size + luggage |
| `transfer.passengers` | int | transfer | — | party total |
| `transfer.luggage_count` | int | transfer | — | party.luggage_count or passengers × 1 |
| `car_rental.drives` | bool | policy | — | — |
| `car_rental.has_license` | bool | policy | — | assumed true unless stated |
| `car_rental.driver_age` | int | car | car (asked separately) | profile |
| `car_rental.car_class` | enum | car | — | party/luggage rule (default) |
| `car_rental.transmission` | enum | car | — | default automatic |
| `car_rental.pickup_location` | location | car | car | arrival airport |
| `car_rental.pickup_datetime` | datetime | car | car | arrival + 1 h |
| `car_rental.dropoff_location` | location | car | — | return departure airport |
| `car_rental.dropoff_datetime` | datetime | car | car | return departure − 3 h |
| `activities.interests` | string[] | activities, itinerary | — | profile |
| `activities.dates` | date[] | activities | — | trip dates |
| `activities.pace` / `itinerary.pace` | relaxed \| moderate \| packed | activities, itinerary | — | default moderate |
| `activities.kid_friendly` | bool | activities | — | inferred true if children > 0 |
| `itinerary.must_see` | string[] | itinerary | — | — |
| `itinerary.day_count` | int | itinerary | — | derived from start/end dates |

If a required slot has no flight selection to derive from, the agent falls back to the shared dates/destination. For car and transfer, without a flight, the default times are 12:00 pickup on `start_date` and 10:00 drop-off on `end_date`. These are marked `default` and shown with a chip.

## 6. Rental-car trigger table (policy layer)

Rules are evaluated top-down; the first match wins.

| # | Condition | Action | ground plan `car_trigger` / `suppression_reason` |
|---|---|---|---|
| 1 | `car_rental.drives=false` or `has_license=false` | Never suggest or run car; if user explicitly asks, explain and offer transfer | `suppression_reason=user_declined_driving` / `no_license` |
| 2 | `driver_age < 21` | Do not run car search; explain minimum age 21; offer transfer | `driver_under_21` |
| 3 | Explicit `car_rental` intent | Run CarRentalAgent (ask `driver_age` if unknown) | `explicit` |
| 4 | Multi-city / road trip (`extra_destinations` non-empty, or `trip_style=road_trip`) | Proactively attach car card with notice | `proactive_multi_city` |
| 5 | Destination in **car-friendly list** | Proactively attach car card with notice | `proactive_destination` |
| 6 | Destination in **transit-rich list** | Do not suggest car; transfer/transit only | `transit_rich_destination` |
| 7 | Children > 0 or luggage_count ≥ 4, **and** trip > 3 nights | Emit `ground_choice_card` (car vs transfer), let user choose | `offer_choice_family` |
| 8 | Otherwise | No car suggestion | `none` |

Proactive triggers (4, 5, 7) fire only when the turn includes a planning intent (`flight`, `hotel`, `itinerary`, or `transfer`). They fire at most **once per destination** (`choice_presented_at_revision` set) unless the user asks. If `driver_age` is unknown at a proactive trigger, the API shows the card with "from" prices and asks the age before a real search.

The transit-rich check (rule 6) takes precedence over rule 7. A family going to Tokyo gets a transfer suggestion, not a choice card. An explicit request (rule 3) beats rule 6: the API still searches, with a gentle note ("Tokyo has excellent transit; parking is costly").

**Car-friendly list (v1, config `api/app/policy/destinations.yaml`):** Iceland, New Zealand, US national parks (Yellowstone, Grand Canyon, Zion, Yosemite, Glacier, Arches/Moab), Hawaii islands (Maui, Kauai, Big Island), Scottish Highlands, Tuscany, Provence, Algarve, Tasmania, Crete, Sardinia, Sicily, Mallorca, Costa Rica, Namibia, Norway fjords, Canadian Rockies (Banff/Jasper), Puerto Rico.

**Transit-rich list (v1):** Tokyo, Osaka, Kyoto, Seoul, Singapore, Hong Kong, London, Paris, New York City, Berlin, Amsterdam, Vienna, Zurich, Taipei, Shanghai, Beijing.

## 7. Transfer / car mutual exclusion

Applied per travel leg (arrival day and departure day) after car pickup/dropoff is known.

| Situation | Arrival leg | Departure leg |
|---|---|---|
| Car picked up at arrival airport (`car_rental.pickup_location` = arrival airport, same day) | **No** pickup transfer (skip, reason `car_pickup_at_arrival_airport`) | — |
| Car dropped off at departure airport | — | **No** dropoff transfer (reason `car_dropoff_at_departure_airport`) |
| Self-drive starts next day or later (`ground_plan.mode=car_rental_next_day`) | **Push** pickup transfer on arrival day; set car `pickup_location` = city/near hotel (inferred), `pickup_datetime` = next day 09:00 | Dropoff transfer only if car is returned in city |
| User picks transfer in `ground_choice_card` | Transfer only; suppress car for this destination | Offer dropoff transfer |
| User picks "neither" | Nothing | Nothing |

If the user explicitly asks for both an airport-pickup car and an airport transfer on the same leg, the API asks once: "You're picking up a car at KEF. Do you still want a transfer from the airport?" If the user confirms, both run.

## 8. Clarification semantics

- **Gate:** for each routed intent, if a required slot (§3) is missing after derivation, the API emits `clarification` for that intent and does not dispatch it. Other complete intents still run.
- **One question per turn**, merging missing slots across intents in natural order (where → when → who). Maximum 2 slots per question.
- **Ambiguity** (city, date like "next weekend" around month boundaries, "the cheaper one" with no cards) produces a clarification with `options`.
- **Pending state:** the question is stored in pending clarification state. The next turn is first interpreted as an answer. NLU receives the pending question in its prompt. If the reply answers it, the API fills the slots and resumes the original intent automatically.
- **Attempts:** after 2 failed attempts for the same slot, the API applies a visible default where one exists (`provenance=default`, chip shown). Otherwise it asks the user to type the value in a specific format.
- **Don't ask for derivable slots.** Never ask for check-in if a flight or start date exists. Never ask room count. Driver age is the exception: it is always asked explicitly before the first car search unless it comes from the profile.
- **Confirm defaults lightly:** inferred/default slots are not questions. They are chips in the UI and mentioned once in the reply ("I assumed 1 room for 2 adults").

## 9. Modification semantics

1. NLU tags `modify_trip` and returns the new slot values (`slots`) and/or `clear_slots`. Phrases like "instead", "actually", "change", "move", "make it", "add a night", or "one more person" signal a modification when the slot already has a value.
2. Relative edits are resolved against current context: "add a night" → `end_date + 1`, "one more adult" → `adults + 1`, "a day later" → both dates +1 unless only one is referenced.
3. **Which date?** "Change departure to the 16th" → `shared.start_date`. "Return on the 22nd" → `shared.end_date`. "Check out a day early" → `hotel.check_out` (category-specific override, `user_stated`). That override decouples the slot from `shared.end_date`.
4. After applying: derivation, then invalidation (architecture §5.4), then `slot_update` and `invalidation` events. The reply confirms the change in one sentence and offers to refresh the stale categories, unless the same turn requested a search.
5. Changes to selections ("switch to the Hilton", "take the second flight") are `modify_trip` with `selection_refs`. They update `selections` and invalidate dependents (e.g. transfer pickup time).
6. If a modified category is **booked**, the API does not change the booking. It replies: "Your hotel is already booked for Jun 15–20. Cancel and rebook for the new dates?"
7. Conflicting values in one utterance ("from the 16th to the 14th") produce a clarification, not a retry.

## 10. Examples

| Utterance (context) | intents | Key slots | Behaviour |
|---|---|---|---|
| "Flights from SFO to Tokyo June 15 to 20 for two" | flight | origin SFO, dest Tokyo, dates, adults 2 | flight_card; no car (transit-rich) |
| "Find me a hotel in Shinjuku too, 4 stars" (after above) | hotel | hotel.area, star_rating_min 4 | hotel city/dates inferred chips |
| "Change departure to the 16th" | modify_trip | start_date 06-16 | invalidation flight+hotel; offer refresh |
| "10 days in Iceland in July, flights from Boston" | flight | dest Iceland/KEF, origin BOS | flight_card + proactive car card (ask driver age) |
| "We land at KEF and grab a car there; also need a transfer?" | car_rental, transfer | — | transfer skipped for arrival leg; ask once |
| "Family of 4 to Orlando for a week, flights and hotel" | flight, hotel | adults 2, children 2 | + ground_choice_card |
| "I'm 19, can I rent a car in LA?" | car_rental | driver_age 19 | blocked, explain, offer transfer |
| "Book the second hotel and the transfer" | modify_trip, confirm_booking | selection_refs | select, then quote card |
| "Fly to Portland next Friday" | flight | — | clarify Portland OR vs ME + origin |
| "Can you help me with my tax return?" | out_of_scope | — | decline politely |
