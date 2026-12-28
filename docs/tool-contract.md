# Tool Contract — Sub-agents, Adapters, Mock Services — v1

This document defines the Python interfaces between the orchestrator, sub-agents, and data adapters, plus the normalized result objects that map 1:1 to cards in `api-contract.md` §8. All models are Pydantic v2 (`api/app/models/`).

## 1. Layering

```
Orchestrator ──► SubAgent.run(ctx, req) ──► Adapter (raw, Expedia-shaped) ──► normalizers ──► *Option ──► Card
                                       └─► TransferMockService / BookingMockService (already normalized)
```

- **Adapters return raw provider payloads**, identical in shape for mock and live.
- **Normalizers** (`app/normalizers/expedia.py`) are the only code that knows Expedia field names.
- **Sub-agents** build queries from `TripContext`, call adapters, normalize, rank, trim, and return an `AgentResult`. They never mutate `TripContext`. They return `proposed_patches` and the orchestrator applies them.

## 2. Sub-agent interface

```python
class AgentRequest(BaseModel):
    turn_id: str
    intent: Intent                       # the routed intent
    trigger: Literal["explicit", "proactive", "refresh", "derived"] = "explicit"
    limit: int = 5
    page: int = 1                        # "show more"

class AgentResult(BaseModel):
    agent: AgentName                     # flight|hotel|transfer|car_rental|activities|itinerary|booking
    status: Literal["ok", "empty", "blocked", "error"]
    card: Card | None                    # discriminated union on `type`
    facts: list[str]                     # short grounded statements for the compose LLM, e.g. "cheapest nonstop $820 pp"
    proposed_patches: list[SlotPatch]    # e.g. transfer.pickup_time inferred (provenance=inferred)
    suggestions: list[Suggestion]        # quick replies
    errors: list[AgentError]
    source: Literal["mock", "live", "mock_fallback"]
    input_hash: str                      # sha256 of the normalized query → cache key in search_results
    ms: int

class SubAgent(Protocol):
    name: AgentName
    required_slots: list[str]
    async def run(self, ctx: TripContext, req: AgentRequest, deps: Deps) -> AgentResult: ...
```

`Deps` carries `expedia: ExpediaAdapter`, `transfers: TransferMockService`, `bookings: BookingMockService`, `clock: Clock`, `llm: LlmClient | None`.

The compose LLM only receives `facts` and option titles/prices. It must not state any price or time absent from them. This is enforced by prompt and by an M2 eval.

### 2.1 Per-agent tools

| Tool (agent) | Input (built from TripContext) | Output |
|---|---|---|
| `search_flights` (FlightAgent) | `FlightQuery{origin: IATA, destination: IATA, depart_date, return_date?, adults, children, child_ages, cabin, nonstop_only, preferred_airlines[], max_price?}` | `FlightCard{options: FlightOption[≤5]}` |
| `search_hotels` (HotelAgent) | `HotelQuery{destination: str, area?, check_in, check_out, adults, children, rooms, min_stars?, max_price_per_night?, amenities[]}` | `HotelCard{options: HotelOption[≤5]}` |
| `quote_transfers` (TransferAgent) | `TransferQuery{direction, airport: IATA, address, datetime, passengers, luggage, vehicle_type?, flight_number?}` | `TransferCard{options: TransferOption[≤3]}` |
| `search_cars` (CarRentalAgent) | `CarQuery{pickup_location, pickup_datetime, dropoff_location, dropoff_datetime, driver_age, car_class?, transmission}` | `CarCard{options: CarOption[≤5]}` |
| `search_activities` (ActivitiesAgent) | `ActivityQuery{destination, start_date, end_date, interests[], kid_friendly, max_price?}` | `ActivityCard{options: ActivityOption[≤6]}` |
| `build_itinerary` (ItineraryAgent) | `ItineraryInput{dates, destination, selections (flight/hotel/transfer/car/activities), pace, interests, must_see}` | `ItineraryCard{days: ItineraryDay[]}` |
| `quote_booking` / `create_booking` / `cancel_booking` (BookingAgent) | see §6 | `BookingCard` |

### 2.2 Ranking (deterministic)

- Flights: score = 0.5·norm(price) + 0.3·norm(duration) + 0.2·stops. Nonstop-only filters out stopping itineraries. Badges: `Cheapest`, `Fastest`, `Nonstop`, `Best value` (lowest score).
- Hotels: filter by min stars and area match (fuzzy on neighborhood), then score = 0.4·price + 0.4·(10−guest_rating) + 0.2·distance_to_area.
- Cars: filter `car_class` ≥ derived class (by seats/bags). Sort by total price.
- Activities: interest match count desc, then rating desc. If `kid_friendly`, exclude 18+ items.
- Budget: `max_total` applied as filter per category when `scope` allows. Otherwise it only re-ranks. If filtering empties the list, the agent returns the 3 cheapest with notice "Nothing under your budget; here are the closest options."

### 2.3 Agent-specific rules

- **FlightAgent:** cities → IATA via `app/data/airports.json` (city code preferred, e.g. TYO, LON, NYC). Selecting a flight produces `key_times.outbound_arrival`, `key_times.return_departure`, `key_places.arrival_airport`, and `key_places.departure_airport` on the selection.
- **HotelAgent:** `rooms` = `hotel.room_count`. Nights = check_out − check_in. If they are ≤ 0, the agent returns status `blocked` with a clarification fact.
- **TransferAgent:** pickup time = arrival + 45 min (international) / +30 min (domestic), unless the user stated a time. Vehicle: ≤3 pax & ≤3 bags → sedan; ≤6 → van; otherwise minibus. Skipped per exclusion rules (`intent-taxonomy.md` §7).
- **CarRentalAgent:** status `blocked` if `driver_age < 21`, `drives=false`, or `has_license=false`. If `driver_age` is missing, status `blocked` with suggestion "How old is the main driver?" Young driver fee applies at age 21–24: +$25/day in mock.
- **ItineraryAgent:** a pure scheduler places fixed items (flights, transfers, check-in 15:00, check-out 11:00, car pickup/dropoff, booked activities). Pace caps activities per day: relaxed 1, moderate 2, packed 3. Free slots get LLM-written suggestions labelled `kind: free` (no prices). If the LLM is unavailable, it uses a template.

## 3. Expedia adapter contract

```python
class ExpediaAdapter(Protocol):
    mode: Literal["mock", "live"]
    async def search_flights(self, q: FlightQuery) -> ExpediaFlightsResponse: ...
    async def search_hotels(self, q: HotelQuery) -> ExpediaHotelsResponse: ...
    async def search_activities(self, q: ActivityQuery) -> ExpediaActivitiesResponse: ...
    async def search_cars(self, q: CarQuery) -> ExpediaCarsResponse: ...
```

Errors raise `AdapterError(code: "timeout"|"auth"|"rate_limited"|"bad_request"|"upstream", retryable: bool)`. The agent converts these to `AgentError` and, if `EXPEDIA_FALLBACK_TO_MOCK=true` and the error is retryable, the agent retries on the mock adapter with `source="mock_fallback"`.

### 3.1 Live adapter

- Upstream: the ExpediaGroup `expedia-travel-recommendations-mcp` server, run locally or hosted, at `EXPEDIA_MCP_BASE_URL`. Endpoints: `POST /expedia/hotels`, `/expedia/flights`, `/expedia/activities`, `/expedia/cars`. These return **recommendations** only; there is no booking or availability hold.
- Auth: the API key from `EXPEDIA_API_KEY`, passed as the server expects. **M1 must confirm the header name and request field names against the repo's README/models before coding the live mapper.** Until then, only `expedia_live.py`'s `_to_request()` functions know these names.
- `httpx.AsyncClient`, timeout 15 s, 1 retry with 500 ms backoff on 5xx/timeout, no retry on 4xx.
- Request mapping (`_to_request`) translates `*Query` to the upstream request model. Unsupported filters (e.g. `nonstop_only` if absent upstream) are applied post-hoc in the agent.
- The key is never logged. Request logs redact it.

### 3.2 Mock adapter

- Fixtures live in `api/app/fixtures/expedia/<category>/<destination_slug>.json`, plus `_generic.json` for unknown destinations. Each file is a **verbatim-shaped** upstream response (same top-level keys, nesting, field names, and value formats as live).
- Required fixture destinations (v1): tokyo, osaka, seoul, singapore, paris, london, rome, barcelona, new-york, orlando, las-vegas, los-angeles, reykjavik-iceland, auckland-new-zealand, queenstown, maui, bali, cancun, yellowstone, grand-canyon, lisbon, banff.
- Deterministic transform per request:
  1. Pick the fixture by destination slug (fallback `_generic`, rename city fields).
  2. Re-date all dates and times relative to the query dates, preserving the local time-of-day and durations.
  3. Scale prices by party size, nights, and days. Apply `seed = int(sha256(input_hash)[:8], 16)` for ±10% price jitter, so identical queries give identical results.
  4. Apply query filters that upstream would apply (stars, price, class).
- Latency simulation: `MOCK_LATENCY_MS` (default 300), so the UI's streaming and skeleton states are visible.
- Fault injection for tests: destination slug `__error__` raises `AdapterError(upstream)`, and `__empty__` returns empty lists.

### 3.3 Upstream-shaped payloads (fixture format)

The shapes below are the v1 working assumption of the recommendation response format. Fields are listed in the order the normalizer reads them. **Before writing fixtures, M1 backend must capture one real response per endpoint (or read the repo's response models) and adjust this section and the fixtures together.** The normalizer tests (§5) catch drift.

Hotels (`/expedia/hotels`):
```json
{ "query": { "destination": "Tokyo", "check_in": "2025-06-16", "check_out": "2025-06-20", "adults": 2, "rooms": 1 },
  "hotels": [ { "id": "5521", "name": "Hotel Gracery Shinjuku", "star_rating": 4.0, "guest_rating": 8.6, "review_count": 3120,
    "neighborhood": "Shinjuku", "address": { "line1": "1-19-1 Kabukicho", "city": "Tokyo", "country_code": "JP" }, "location": { "latitude": 35.6948, "longitude": 139.7016 },
    "price": { "nightly": { "value": 182.0, "currency": "USD" }, "total": { "value": 728.0, "currency": "USD" } },
    "room_name": "Standard Double", "is_refundable": true, "amenities": ["FREE_WIFI", "BREAKFAST_AVAILABLE"],
    "image_url": "https://images.example/5521.jpg", "url": "https://www.expedia.com/h5521" } ] }
```

Flights (`/expedia/flights`):
```json
{ "query": { "origin": "SFO", "destination": "TYO", "departure_date": "2025-06-16", "return_date": "2025-06-20", "adults": 2, "cabin_class": "ECONOMY" },
  "flights": [ { "id": "8c21", "total_price": { "value": 1640.0, "currency": "USD" }, "is_refundable": false, "seats_left": 4,
    "legs": [ { "departure_airport": "SFO", "arrival_airport": "HND", "departure_time": "2025-06-16T11:20:00-07:00", "arrival_time": "2025-06-17T14:45:00+09:00", "duration": "PT11H25M", "stops": 0,
      "segments": [ { "airline_code": "UA", "airline_name": "United", "flight_number": "837", "departure_airport": "SFO", "arrival_airport": "HND", "departure_time": "2025-06-16T11:20:00-07:00", "arrival_time": "2025-06-17T14:45:00+09:00", "equipment": "B789" } ] } ],
    "url": "https://www.expedia.com/..." } ] }
```

Activities (`/expedia/activities`):
```json
{ "query": { "destination": "Tokyo", "start_date": "2025-06-17", "end_date": "2025-06-20" },
  "activities": [ { "id": "771", "title": "Tsukiji Outer Market Food Tour", "categories": ["FOOD_AND_DRINK", "TOURS"], "duration": "PT3H",
    "price": { "value": 89.0, "currency": "USD" }, "rating": 4.8, "review_count": 1204, "location_name": "Tsukiji", "is_free_cancellation": true,
    "image_url": "...", "url": "..." } ] }
```

Cars (`/expedia/cars`):
```json
{ "query": { "pickup_location": "KEF", "pickup_datetime": "2025-07-02T16:00:00", "dropoff_location": "KEF", "dropoff_datetime": "2025-07-09T07:00:00" },
  "cars": [ { "id": "3310", "vendor": { "name": "Hertz", "code": "ZE" }, "category": "SUV", "make_model": "Toyota RAV4 or similar", "passenger_capacity": 5, "bag_capacity": 4,
    "transmission": "AUTOMATIC", "fuel_policy": "FULL_TO_FULL", "unlimited_mileage": true, "is_free_cancellation": true,
    "price": { "total": { "value": 742.0, "currency": "USD" }, "daily": { "value": 106.0, "currency": "USD" } },
    "pickup": { "code": "KEF", "name": "Keflavík Airport" }, "dropoff": { "code": "KEF", "name": "Keflavík Airport" }, "url": "..." } ] }
```

### 3.4 Normalization mapping (raw → option)

| Option field | Hotels | Flights | Activities | Cars |
|---|---|---|---|---|
| `option_id` | `"ht_" + id` | `"fl_" + id` | `"ac_" + id` | `"car_" + id` |
| price | `price.total` / `price.nightly` → `Money` | `total_price`; `price_per_traveler` = total / (adults+children) | `price` | `price.total`, `price.daily` |
| key display | `name, star_rating (int round), guest_rating, neighborhood→area, address joined` | legs → `legs[]` with `direction` by index (0 outbound, last return); `duration` ISO-8601 → minutes; `airline_code+flight_number` → `UA837` | `categories` → lowercase first match in interest map (`FOOD_AND_DRINK→food`) | `category` lower → `car_class`; `passenger_capacity→seats`; `bag_capacity→bags` |
| flags | `is_refundable→free_cancellation`; amenities lower-case | `is_refundable→refundable` | `is_free_cancellation→free_cancellation` | `is_free_cancellation→free_cancellation` |
| link | `url→deeplink` | `url→deeplink` | `url→deeplink` | `url→deeplink` |

Missing optional upstream fields map to `null`, and the card hides them. A missing required field (id, name/title, price) drops that item and logs a warning.

## 4. Transfer mock service (always mock)

```python
class TransferMockService:
    async def quote(self, q: TransferQuery) -> list[TransferOption]
```
- Data: `api/app/fixtures/transfers.json` holds per-airport base fares and drive minutes to city center by area: `{ "HND": { "base_usd": {"sedan": 85, "van": 120, "minibus": 210, "shared_shuttle": 25}, "areas": {"Shinjuku": 45, "Ginza": 35, "_default": 50} } }`. Unknown airports use `_default`.
- It returns up to 3 options: the requested or derived vehicle, one larger, and a shared shuttle (if ≤4 pax). Prices are deterministic: `base × (1 + 0.1 × max(0, luggage − capacity))`.
- `provider: "DemoTransfers"`, `meet_and_greet: true` for private vehicles, `free_cancellation_hours: 24`.

## 5. Booking mock service

```python
class BookingMockService:
    async def quote(self, session_id, selections: list[Selection]) -> Quote          # 15-min expiry, taxes = 6%
    async def create(self, quote_id, traveler, payment, idempotency_key) -> Booking
    async def cancel(self, booking_id, categories: list[Category] | None) -> Booking
```
- `quote` rejects selections whose `status != "selected"` or whose results are stale (`selection_invalid`).
- `create` is idempotent on `idempotency_key`. `card_last4 == "0002"` → `PaymentDeclined`. Otherwise it creates `DEMO-XXXXX` codes and per-item references, and sets selections to `booked`.
- `cancel` sets item statuses to `cancelled`, then sets the booking to `partially_cancelled` or `cancelled`. It always succeeds (demo), and refund = full amount if `free_cancellation`, else 0, shown on the card.
- Persistence: `bookings` and `booking_items` tables (SQLModel).

## 6. Normalized option objects

The models are defined once in `api/app/models/options.py` and mirrored in `web/lib/types.ts`. Generate the TypeScript types from the FastAPI OpenAPI schema with `openapi-typescript`, or keep them hand-synced with a contract test. The field lists are in `api-contract.md` §8.1–8.8.

```python
class Money(BaseModel): amount: float; currency: str = "USD"

class FlightSegment(BaseModel): carrier: str; carrier_name: str | None; flight_number: str; origin: str; destination: str; departure: datetime; arrival: datetime; aircraft: str | None
class FlightLeg(BaseModel): direction: Literal["outbound","return","segment"]; origin: str; destination: str; departure: datetime; arrival: datetime; duration_minutes: int; stops: int; segments: list[FlightSegment]
class FlightOption(BaseModel): option_id: str; trip_type: TripType; total_price: Money; price_per_traveler: Money; cabin: Cabin; refundable: bool | None; seats_left: int | None; legs: list[FlightLeg]; badges: list[str] = []; deeplink: str | None

class HotelOption(BaseModel): option_id: str; name: str; star_rating: int | None; guest_rating: float | None; review_count: int | None; area: str | None; address: str | None; lat: float | None; lng: float | None; image_url: str | None; room_type: str | None; price_per_night: Money; total_price: Money; nights: int; free_cancellation: bool | None; amenities: list[str] = []; deeplink: str | None; badges: list[str] = []

class Place(BaseModel): type: Literal["airport","address","city"]; code: str | None = None; label: str
class TransferOption(BaseModel): option_id: str; direction: Literal["pickup","dropoff"]; vehicle_type: VehicleType; max_passengers: int; max_bags: int; from_: Place = Field(alias="from"); to: Place; pickup_time: datetime; pickup_time_provenance: Provenance; flight_number: str | None; duration_minutes: int; price: Money; provider: str; meet_and_greet: bool; free_cancellation_hours: int

class CarEndpoint(BaseModel): location: str; label: str; datetime: datetime
class CarOption(BaseModel): option_id: str; vendor: str; car_class: CarClass; model_example: str | None; seats: int; bags: int; transmission: Literal["automatic","manual"]; fuel_policy: str | None; pickup: CarEndpoint; dropoff: CarEndpoint; total_price: Money; price_per_day: Money; unlimited_mileage: bool | None; free_cancellation: bool | None; min_driver_age: int = 21; young_driver_fee: Money | None; deeplink: str | None

class ActivityOption(BaseModel): option_id: str; title: str; category: str | None; duration_minutes: int | None; price: Money; rating: float | None; review_count: int | None; image_url: str | None; location_label: str | None; free_cancellation: bool | None; available_dates: list[date] = []; deeplink: str | None

class ItineraryItem(BaseModel): time: str | None; kind: ItineraryKind; ref_option_id: str | None; label: str
class ItineraryDay(BaseModel): date: date; title: str; items: list[ItineraryItem]
```

`Card` is a discriminated union on `type`: `FlightCard | HotelCard | TransferCard | CarCard | ActivityCard | ItineraryCard | GroundChoiceCard | BookingCard`. Each card has the common header from `api-contract.md` §8.

## 7. Contract tests (required in M1)

- Each fixture file parses into its `Expedia*Response` Pydantic model (`extra="allow"` so unknown upstream fields don't fail).
- Each normalizer maps every fixture to valid options with no dropped items.
- Mock determinism: the same query twice gives byte-identical cards.
- Live smoke test (skipped without `EXPEDIA_API_KEY`): one call per endpoint parses with the same models. This is the drift detector between fixtures and the real MCP.
