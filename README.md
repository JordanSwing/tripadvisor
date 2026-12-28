# Voyage — AI Travel Concierge (Demo)

A mobile-first, English-only conversational travel planning demo. Chat naturally to search and plan **flights, hotels, airport transfers, rental cars, activities, and a day-by-day itinerary**, with a shared trip memory and simulated booking. Expedia Travel Recommendations MCP is search-only; bookings are simulated.

## What is implemented (M0 + M1)

- **Backend** (`api/`, FastAPI + Pydantic v2 + SQLite): full v1 API from `docs/api-contract.md`, SSE streaming chat, shared `TripContext` with provenance (`user_stated | inferred | default`) and invalidation, intent routing (`docs/intent-taxonomy.md`), rental-car triggers and transfer/car mutual exclusion, deterministic mock Expedia adapters shaped like the live endpoints (`EXPEDIA_MODE=mock|live`), transfer mock service, simulated booking quote/confirm/cancel, profiles, and 100-case intent eval harness.
- **Frontend** (`web/`, Next.js 16 App Router + TypeScript + Tailwind): mobile-first chat UI with streaming SSE rendering, cards for every category, ground choice card, booking card, trip details sheet with provenance chips + confirm/edit, stale/needs-refresh badges and refresh actions, PWA manifest.
- **Default runs keyless**: `LLM_MODE=mock` (deterministic rule-based NLU stub) and `EXPEDIA_MODE=mock` (fixtures). Live modes activate automatically when keys are configured.

## Run locally

### 1. Backend (`api/`, port 8000)
```bash
cd api
uv sync
uv run uvicorn app.main:app --reload --port 8000
```
OpenAPI docs: http://localhost:8000/docs · health: http://localhost:8000/api/v1/health

Create `api/.env` (or copy root `.env.example` into `api/.env`) to configure:
- `DEEPSEEK_API_KEY=...` + `LLM_MODE=live` for DeepSeek function-calling NLU and replies (optional)
- `EXPEDIA_API_KEY=...` + `EXPEDIA_MODE=live` + `EXPEDIA_MCP_BASE_URL=http://localhost:9900` once the Expedia MCP server is running with a key (optional)
- Never commit `.env`.

### 2. Frontend (`web/`, port 3000)
```bash
cd web
npm install
npm run dev
```
Open http://localhost:3000. Configure `web/.env.local` if the API is not on `http://localhost:8000`:
```
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

## Test & verify

```bash
# backend unit/contract/API tests (11 tests, offline, no keys needed)
cd api && uv run pytest -q

# frontend typecheck, lint, production build
cd web && npm run tsc && npm run lint && npm run build

# intent routing eval (100 English cases; offline mock stub)
cd api && uv run python ../evals/run_intent_eval.py --report ../evals/reports/mock.json
# live DeepSeek eval (once DEEPSEEK_API_KEY is available):
cd api && DEEPSEEK_API_KEY=... uv run python ../evals/run_intent_eval.py --live --enforce --report ../evals/reports/live.json
```
Latest offline mock-stub score: **100.0% intent exact match**, **100.0% slot accuracy** across 248 asserted slots (after M2 NLU heuristic fixes; these are calibration checks for the deterministic stub, not DeepSeek model quality).

## Demo scripts to try

1. **Flights + hotels + shared memory**  
   "Flights from SFO to Tokyo on 2025-06-15, returning 2025-06-20, for two adults." → select a flight → "Find a 4-star hotel in Shinjuku" (dates/city are inferred with chips) → select a hotel.
2. **Modification + invalidation**  
   "Change departure to 2025-06-16" → flight/hotel cards show **Needs refresh**, selections need reconfirm; tap Refresh all → results re-run and cards refresh.
3. **Rental-car triggers / transit suppression**  
   "Plan a 10-day road trip around Iceland with flights from Boston, starting 2025-07-01." → flight + itinerary + proactive car card with notice.  
   "Family of four with lots of luggage going to Tokyo for a week — flights and hotel from SFO, 2025-06-15 to 2025-06-22." → no car suggestion (transit-rich).  
   "We're a family of 4 with 5 suitcases going to Orlando for 6 days from 2025-06-10 to 2025-06-16 — do we need a car or transfers?" → ground choice card (car vs transfer).
4. **Under-21 / no-license**  
   "Can I rent a car if I'm 19?" → blocked explanation, suggests transfer.
5. **Transfer + simulated booking**  
   After selecting a flight/hotel: "Book an airport transfer" → select → "Book it" → quote card → Confirm booking → confirmed demo code / Cancel.
6. **Itinerary**  
   "Plan a 5-day itinerary for Tokyo from 2025-06-15 to 2025-06-20, moderate pace." → day-by-day timeline.

## Known gaps / notes

- **Expedia live path is untested end-to-end** because no Expedia API key is available yet; mock fixtures mirror the documented Expedia MCP endpoint shapes and normalizers are shared. Set `EXPEDIA_MODE=live` once connected; startup safely forces mock without a key.
- **DeepSeek live NLU/compose** requires `DEEPSEEK_API_KEY`; offline mock NLU is deterministic and general-purpose (not tuned to dataset ids).
- **Booking/payment is simulated** and clearly labelled; Expedia MCP supports recommendations/search only.
- Airport transfers are always mock (Expedia cars = rental cars).
- UI is English-only and mobile-first; docs live in `docs/`.
