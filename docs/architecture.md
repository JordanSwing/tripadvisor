# Architecture — AI Travel Concierge (Demo)

Status: M0 spec · Version: `v1` · Owner: lead architect

## 1. Goals and non-goals

**Goals**
- Mobile-first, English-only conversational web app (PWA) where a user plans a trip in natural language: flights, hotels, airport transfers, car rentals, activities, and a day-by-day itinerary.
- One orchestrator ("trip planner") that extracts multi-label intent and slots, writes to a shared `TripContext`, routes to specialized sub-agents, and merges their output into a single streamed reply with embedded cards.
- Deterministic, keyless demo by default (`EXPEDIA_MODE=mock`), with a switch to the live Expedia Travel Recommendations MCP.
- Simulated booking and payment with a clear "demo — no real booking" label.
- Visible slot provenance (`user_stated | inferred | default`) and explicit invalidation when an upstream slot changes.

**Non-goals (demo scope)**
- Real booking, payment, PNRs, or ticketing. Expedia MCP is search/recommendations only.
- Authentication beyond an anonymous session plus an optional local `user_id`.
- Multi-language UI, accessibility certification, or production scaling.

## 2. System diagram

```
┌─────────────────────────── Browser (PWA, mobile-first) ───────────────────────────┐
│  Next.js App Router (web/)                                                        │
│  ChatView ── MessageList ── Cards (flight/hotel/transfer/car/itinerary/booking)   │
│  TripPanel (slots + provenance chips + "needs refresh" badges)                    │
│  useChatStream (fetch + ReadableStream SSE parser)                                │
└───────────────┬──────────────────────────────────────────────┬────────────────────┘
                │ POST /api/v1/chat/stream (SSE)               │ REST (sessions, context, bookings)
                ▼                                              ▼
┌───────────────────────────── FastAPI (api/) ──────────────────────────────────────┐
│  routers/  chat · sessions · context · bookings · health                          │
│                                                                                   │
│  ┌──────────────────────── Orchestrator (trip planner) ───────────────────────┐  │
│  │ 1. load memory (history+summary, TripContext, profile)                      │  │
│  │ 2. NLU: DeepSeek function call `route_and_extract` → Pydantic validate      │  │
│  │    (retry ×2 with error feedback → else clarify)                            │  │
│  │ 3. apply slot patch → derivation engine → invalidation engine               │  │
│  │ 4. policy: rental-car triggers, transfer/car exclusion, clarification gate │  │
│  │ 5. dispatch sub-agents (asyncio.gather, per-agent timeout)                  │  │
│  │ 6. merge: compose reply text (DeepSeek, streamed) + cards                   │  │
│  └──────┬─────────┬──────────┬───────────┬────────────┬────────────┬──────────┘  │
│         ▼         ▼          ▼           ▼            ▼            ▼             │
│     FlightAg  HotelAg   TransferAg   CarRentalAg  ActivitiesAg  ItineraryAg       │
│         │         │          │           │            │            │  BookingAg   │
│         ▼         ▼          ▼           ▼            ▼            │      │       │
│  ┌──────────── adapters/ ───────────────────────────────┐          │      ▼       │
│  │ ExpediaAdapter (Protocol)                            │          │  BookingMock │
│  │   ├─ MockExpediaAdapter  (fixtures/expedia/*.json)   │          │  (SQLite)    │
│  │   └─ LiveExpediaAdapter  (HTTP → Expedia MCP server) │          │              │
│  │ TransferMockService (always mock)                    │          │              │
│  └──────────────────────────────────────────────────────┘          │              │
│                                                                    │              │
│  SQLite (SQLModel): sessions · messages · trip_contexts · search_results ·        │
│                     bookings · user_profiles                                       │
└───────────────────────────────────────────────────────────────────────────────────┘
                │ (live mode only)
                ▼
   Expedia Travel Recommendations MCP (ExpediaGroup/expedia-travel-recommendations-mcp)
   /expedia/hotels · /expedia/flights · /expedia/activities · /expedia/cars
   DeepSeek API (OpenAI-compatible chat completions)
```

## 3. Request lifecycle (one chat turn)

1. **Client** sends `POST /api/v1/chat/stream` with `{session_id, message, client_message_id}`. The response is `text/event-stream`.
2. **Load memory.** The API reads the last N=12 messages plus the rolling summary, the current `TripContext` (with `revision`), and the user profile, if one exists.
3. **NLU.** DeepSeek is called with one tool, `route_and_extract` (schema in `intent-taxonomy.md` §6), using `tool_choice` forced, `temperature=0`. The output is validated with Pydantic `NluResult`.
   - On validation error, the API re-prompts with the validation errors appended, up to 2 retries.
   - If all retries fail, it emits a generic clarification and does not change the context.
   - Emits `intent` event.
4. **Apply patch.** The slot patch is merged into `TripContext` with provenance `user_stated`. The **derivation engine** fills dependent slots (`inferred`/`default`). The **invalidation engine** marks dependent results `stale`. The `revision` is incremented. Emits one `slot_update` event per change and `invalidation` if any.
5. **Policy.** The API evaluates rental-car trigger rules, transfer/car mutual exclusion, and the clarification gate, which checks required slots per routed intent. If required slots are missing for an intent, that intent is not dispatched; a `clarification` event plus question text is produced instead. Other intents still run (partial progress).
6. **Dispatch.** Eligible sub-agents run concurrently, with a timeout of 8 s mock / 20 s live each. Each returns `AgentResult {cards[], facts[], suggestions[], errors[]}`. Results are persisted to `search_results` keyed by `(session_id, category, input_hash)`.
7. **Merge and compose.** Cards are emitted as soon as each agent finishes (`*_card` events). A final DeepSeek call (no tools, streamed) writes the natural-language reply from the structured facts, emitting `delta` events. Then come `suggestions` (quick-reply chips) and `done`.
8. **Persist.** The user and assistant messages (text plus card references) are stored. Every 10 turns the summary is refreshed asynchronously.

Ordering guarantee per turn: `ack → intent → slot_update* → invalidation? → clarification? → (card | delta)* → suggestions? → done`. On any fatal failure the stream emits `error` and then `done`.

## 4. Orchestrator and sub-agent responsibilities

| Component | Owns | Does NOT do |
|---|---|---|
| **Orchestrator** | NLU call, slot patching, derivation, invalidation, policy (car/transfer), clarification, dispatch, reply composition, SSE emission | Call Expedia directly; invent prices |
| **FlightAgent** | Build flight query from shared + flight slots; rank (price, duration, stops); return ≤5 `FlightOption` | Booking |
| **HotelAgent** | Hotel query (city defaults to destination, dates from flights); rank; ≤5 `HotelOption` | — |
| **TransferAgent** | Mock transfer quotes; infer pickup time from arrival flight (+45 min intl / +30 min domestic) | Run when a car is picked up at the same airport on the same leg |
| **CarRentalAgent** | Car query; derive pickup/dropoff time and location, car class; enforce driver-age ≥21 | Run if `drives=false` or `has_license=false` |
| **ActivitiesAgent** | Activities by destination + interests; ≤6 `ActivityOption` | — |
| **ItineraryAgent** | Day-by-day plan from selected flight/hotel/activities and pace; pure function + LLM text polish | External calls |
| **BookingAgent** | Validate selections, quote total, simulate payment, create booking record, cancel | Real payment |

Sub-agents are plain async Python classes implementing `SubAgent.run(ctx: TripContext, intent_slots, deps) -> AgentResult`. They are not separate LLM agents, apart from small optional LLM calls for ranking explanations. This keeps the demo deterministic and testable.

## 5. Memory and invalidation design

### 5.1 Three layers

| Layer | Storage | Content | Lifetime |
|---|---|---|---|
| L1 Conversation | `messages` table + `sessions.summary` | Raw turns (last 12 sent to LLM) + rolling summary | Session |
| L2 TripContext | `trip_contexts` (JSON column, validated against `trip-context.schema.json`) | Shared slots, category slots, selections, result status, bookings refs | Session |
| L3 Profile | `user_profiles` | Long-term preferences (home airport, cabin, hotel stars, seat, dietary, drives, loyalty) | Across sessions (keyed by `user_id`) |

Profile values seed slots with provenance `default` and `source: "profile"`. They never override `user_stated`.

### 5.2 Slot wrapper

Every slot value is wrapped:

```json
{ "value": "2025-06-16", "provenance": "user_stated", "source": "turn:7", "confirmed": true, "updated_at": "..." , "derived_from": null }
```

- `user_stated` → `confirmed: true` automatically.
- `inferred` / `default` → `confirmed: false`. The UI shows a subtle chip ("Inferred: check-in Jun 16 · Confirm / Edit"). Confirming flips `confirmed=true` without changing provenance.
- Derived slots record `derived_from: ["flight.outbound_arrival", ...]`.

### 5.3 Derivation rules (engine runs after every patch)

| Target | Rule | Provenance |
|---|---|---|
| `hotel.city` | = `shared.destination_city` | inferred |
| `hotel.check_in` | = selected outbound flight arrival date, else `shared.start_date` | inferred |
| `hotel.check_out` | = selected return flight departure date, else `shared.end_date` | inferred |
| `hotel.room_count` | `ceil(adults/2)`, children share; min 1 | default |
| `transfer.pickup_time` | arrival time + 45 min (intl) / +30 min (domestic) | inferred |
| `transfer.airport` | arrival airport IATA | inferred |
| `transfer.address` | selected hotel address (non-airport end) | inferred |
| `transfer.passengers` | adults + children | inferred |
| `car_rental.pickup_location` | arrival airport | inferred |
| `car_rental.pickup_datetime` | arrival time + 1 h | inferred |
| `car_rental.dropoff_location` | departure (return) airport | inferred |
| `car_rental.dropoff_datetime` | return flight departure − 3 h | inferred |
| `car_rental.car_class` | party ≤2 & bags ≤2 → compact; ≤4 → midsize; ≤5 or bags>4 → suv; ≥6 → minivan | default |
| all `party` consumers | sync from `shared.party` | inferred |

A derived slot is **never overwritten** if its current provenance is `user_stated`. When the upstream changes, a derived slot whose provenance is `inferred`/`default` is recomputed.

### 5.4 Dependency graph and invalidation

```
shared.origin_city ─────────────► flight.results
shared.destination_city ─┬──────► flight.results, hotel.city→hotel.results,
                         │        activities.results, car.results, transfer.results
shared.start_date ───────┼──────► flight.results, hotel.check_in→hotel.results, car.*, itinerary
shared.end_date ─────────┼──────► flight.results, hotel.check_out→hotel.results, car.*, itinerary
shared.party ────────────┼──────► all results; hotel.room_count; car_rental.car_class
shared.budget ───────────┴──────► flight/hotel/car/activities results (re-rank only)
flight.selected ────────────────► hotel.check_in/out, transfer.pickup_time, car_rental.pickup/dropoff_datetime, itinerary
hotel.selected ─────────────────► transfer.address, itinerary
activities.selected ────────────► itinerary
```

When a slot changes:
1. Walk the graph and set `results.<category>.status = "stale"` with a `stale_reason` ("start_date changed 2025-06-15→2025-06-16").
2. If a **selection** in a stale category exists, set `selection.status = "needs_reconfirm"`. Never silently drop it.
3. If a **booking** exists for an affected category, do not alter it. Add a warning, and the orchestrator asks whether to cancel and rebook.
4. Emit an `invalidation` SSE event. The orchestrator's reply asks: "I moved your departure to Jun 16. Your flight and hotel results are out of date. Refresh them now?" with quick replies `Refresh all` / `Only flights` / `Not now`.
5. If the user's same utterance also requested a search ("change to the 16th and find flights"), the API re-runs immediately without asking.

## 6. Mock vs live Expedia adapter

```
ExpediaAdapter (Protocol)
  search_flights(FlightQuery)   -> ExpediaFlightsResponse
  search_hotels(HotelQuery)     -> ExpediaHotelsResponse
  search_activities(ActQuery)   -> ExpediaActivitiesResponse
  search_cars(CarQuery)         -> ExpediaCarsResponse
```

- `EXPEDIA_MODE=mock` (default): `MockExpediaAdapter` loads `api/app/fixtures/expedia/{hotels,flights,activities,cars}/*.json`. These are raw payloads in **the same shape as the Expedia MCP endpoints**. The adapter filters, seeds, and re-dates them deterministically (`seed = hash(query)`), so identical queries return identical results.
- `EXPEDIA_MODE=live`: `LiveExpediaAdapter` calls `EXPEDIA_MCP_BASE_URL` + `/expedia/{hotels|flights|activities|cars}` with header `key: $EXPEDIA_API_KEY`. Timeout is 15 s with 1 retry on 5xx/timeout. On failure it emits `error` (recoverable) and, if `EXPEDIA_FALLBACK_TO_MOCK=true`, falls back to mock with `source: "mock_fallback"` shown on cards.
- Startup check: if `EXPEDIA_MODE=live` and there is no key, the app logs a warning and forces mock. `/api/v1/health` reports the effective mode.
- Both adapters return the **raw Expedia-shaped** response. A single `normalizers/` module maps raw → normalized `*Option` objects (see `tool-contract.md`). This guarantees mock and live go through the same mapping code.
- Transfers and booking are always mock (`TransferMockService`, `BookingMockService`).

## 7. Repo layout

```
tripadvisor/
├── docs/                      # this spec (M0)
├── web/                       # Next.js App Router frontend
│   ├── app/(chat)/page.tsx, app/layout.tsx, app/manifest.ts
│   ├── components/chat/*, components/cards/*, components/trip/*, components/ui/* (shadcn)
│   ├── lib/sse.ts, lib/api.ts, lib/types.ts (generated from contracts)
│   ├── hooks/useChatStream.ts, hooks/useTripContext.ts
│   └── public/icons/*, public/sw.js
├── api/                       # FastAPI backend
│   ├── app/main.py, app/config.py, app/db.py
│   ├── app/routers/{chat,sessions,context,bookings,health}.py
│   ├── app/orchestrator/{planner,nlu,derivation,invalidation,policy,compose,sse}.py
│   ├── app/agents/{flight,hotel,transfer,car_rental,activities,itinerary,booking}.py
│   ├── app/adapters/{base,expedia_mock,expedia_live,transfer_mock,booking_mock}.py
│   ├── app/normalizers/expedia.py
│   ├── app/models/{trip_context,nlu,events,options,db}.py
│   ├── app/fixtures/expedia/{flights,hotels,activities,cars}/*.json, fixtures/transfers.json
│   └── tests/
├── evals/
│   ├── intent_cases.jsonl
│   └── run_intent_eval.py      # (M1)
└── README.md                   # (M1)
```

## 8. Environment variables

| Var | Default | Required | Purpose |
|---|---|---|---|
| `DEEPSEEK_API_KEY` | — | yes (except `LLM_MODE=mock`) | DeepSeek auth |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | no | OpenAI-compatible base URL |
| `DEEPSEEK_MODEL` | `deepseek-chat` | no | NLU + compose model |
| `LLM_MODE` | `live` | no | `mock` uses a rule-based NLU stub for offline tests/CI |
| `EXPEDIA_MODE` | `mock` | no | `mock` \| `live` |
| `EXPEDIA_API_KEY` | — | only if live | Expedia MCP key |
| `EXPEDIA_MCP_BASE_URL` | `http://localhost:9900` | only if live | Base URL of the Expedia MCP server (streamable-http/REST) |
| `EXPEDIA_FALLBACK_TO_MOCK` | `true` | no | Fall back on live errors |
| `DATABASE_URL` | `sqlite:///./data/concierge.db` | no | SQLModel URL |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | no | Comma-separated allowed web origins |
| `LOG_LEVEL` | `INFO` | no | |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | web | Backend URL for the browser |

Secrets live only in `.env` files (git-ignored) or the deployment environment, and are never logged. `.env.example` files are committed in M1.

## 9. Cross-cutting

- **Versioning:** all REST and SSE payloads carry `"v": 1`. URL prefix `/api/v1`.
- **Dates:** ISO 8601. Dates are `YYYY-MM-DD`. Datetimes are local to the airport/city with offset (`2025-06-16T14:05:00+09:00`). Relative dates ("next Friday") are resolved server-side using the session's `client_timezone` and `now` passed to the NLU prompt.
- **Money:** `{ "amount": 412.5, "currency": "USD" }`, display currency USD in the demo.
- **Observability:** each turn has a `turn_id`; log NLU raw output, validation retries, agent timings.
- **Safety:** the out-of-scope intent gets a polite decline. Stored user text is never echoed into shell/SQL. Use SQLModel parameterized queries only.
