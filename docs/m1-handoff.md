# M1 Handoff — Parallel Frontend / Backend Build & M2 QA Plan

Status: M0 complete · Version `v1` · Source of truth: `docs/architecture.md`, `docs/api-contract.md`, `docs/intent-taxonomy.md`, `docs/tool-contract.md`, `docs/trip-context.schema.json`, `evals/intent_cases.jsonl`.

## 1. Ground rules for M1

- **Frontend owner:** Gemini 4 Neon (`gemini-4-neon`, provider `custom`). Owns **`web/**` only**.
- **Backend owner:** DeepSeek V4 Pro (`deepseek-v4-pro`) or GLM 5.4 (`glm-5.4`), provider `custom`. Owns **`api/**`, `evals/run_intent_eval.py`, root `.env.example`, `.gitignore`**.
- **Lead / integration:** Cindy orchestrates; Main brain (Claude) resolves contract disputes. Neither frontend nor backend edits the other's tree. Never commit or push from a worker; the lead reviews and commits.
- **Contract is frozen.** Field names, endpoint paths, intent labels, slot paths, SSE event types and card payloads come from the M0 docs. Any change must be proposed to the lead, written in the docs, and announced to both sides before implementation.
- **Default runtime is keyless:** `EXPEDIA_MODE=mock`, `LLM_MODE=mock` (rule-based NLU stub) so everything runs and tests offline. `LLM_MODE=live` uses `DEEPSEEK_API_KEY`; `EXPEDIA_MODE=live` uses `EXPEDIA_API_KEY` + `EXPEDIA_MCP_BASE_URL` once available.
- **English-only UI.** All user-facing copy, cards, errors, quick replies, and empty states are English. Demo disclaimers ("Demo only. No real booking or charge is made.") are required on booking surfaces.
- **No secrets in git.** Only `.env.example` files are committed; `.env` is ignored. Never log keys or full user PII.

## 2. Backend M1 tasks (`api/`, `evals/`)

### 2.1 Scaffold & config
- `api/pyproject.toml` (uv), `api/app/main.py` (FastAPI app + CORS from `CORS_ORIGINS` + `/api/v1` router mounting), `api/app/config.py` (pydantic-settings for every env var in `architecture.md` §8; startup warning + forced mock when `EXPEDIA_MODE=live` without key; effective modes exposed in `/api/v1/health`).
- `api/app/db.py` (SQLModel engine, `DATABASE_URL` default `sqlite:///./data/concierge.db`, create tables on startup) and `api/app/models/db.py` tables: `sessions` (id, summary, created/updated, client_timezone, user_id), `messages` (turn_id, role, content, created_at), `trip_contexts` (session_id, revision, json), `search_results` (result_id, category, input_hash, source, payload json, created_at), `bookings` (booking_id, session_id, status, payload json), `user_profiles` (user_id, preferences json).
- `api/.env.example` with all variables + comments. Root `.gitignore` covering `.env`, `web/.env*` except example, `node_modules/`, `.next/`, `__pycache__/`, `.venv/`, `data/`, `.DS_Store`, coverage artifacts.
- `api/app/data/airports.json` (major city/airport codes; city code resolution per `tool-contract.md` §2.3), `api/app/policy/destinations.yaml` (car-friendly and transit-rich lists from `intent-taxonomy.md` §6).

### 2.2 Models & validation
- `api/app/models/trip_context.py`: Pydantic v2 models for every TripContext field, slot wrappers (`value`, `provenance`, `source`, `confirmed`, `updated_at`, `derived_from`), enums exactly matching `trip-context.schema.json` (including optional `shared.party.luggage_count`, `hotel.amenities`, `activities.dates`, `itinerary.day_count`, `ground_plan`, `results`, `selections`, `bookings`, `pending`).
- `api/app/models/nlu.py` (`NluResult`: intents, confidence, slots as flat path→value, clear_slots, selection_refs, ambiguities, duration_nights, cancel_scope), `events.py` (SSE event union exactly as `api-contract.md` §3.1), `options.py` (`FlightOption`, `HotelOption`, `TransferOption`, `CarOption`, `ActivityOption`, `ItineraryDay`, `BookingCard`, `GroundChoiceCard`, etc.), `cards.py` if needed.
- Contract tests validating stored contexts against `docs/trip-context.schema.json` and serializing every card/event type to the documented shape.

### 2.3 Adapters, normalizers, mock services
- `api/app/adapters/base.py` (`ExpediaAdapter` Protocol as in `tool-contract.md` §3; `TransferMockService`; `BookingMockService`).
- `api/app/adapters/expedia_mock.py`: loads fixtures, filters/seeds deterministically (`seed = hash(normalized_query)`), re-dates results relative to query; returns **raw Expedia-shaped** payloads identical in shape to the live endpoints.
- `api/app/fixtures/expedia/{flights,hotels,activities,cars}/*.json`: ≥12 flights across ≥6 routes, ≥10 hotels in ≥6 cities, ≥10 activities in ≥5 cities, ≥8 car classes/locations; include data for demo routes (SFO–Tokyo, Boston–London, London–Barcelona, Singapore–Sydney, Iceland/KEF, Orlando, Maui, Salt Lake City) plus fixtures covering edge cases (no results, budget overflow). `api/app/fixtures/transfers.json` (vehicles + rate table) and `api/app/fixtures/airports.json` if needed.
- `api/app/normalizers/expedia.py`: only module aware of raw Expedia field names; raw → normalized options per `tool-contract.md` §3.4; preserves option ids stable across identical queries.
- `api/app/adapters/expedia_live.py`: HTTP client to `EXPEDIA_MCP_BASE_URL` + `/expedia/{hotels,flights,activities,cars}` with `key: $EXPEDIA_API_KEY`, 15 s timeout, 1 retry on 5xx/timeout, error → optional `EXPEDIA_FALLBACK_TO_MOCK` with `source: mock_fallback`. Cannot be integration-tested without key; keep unit tests with a mocked HTTP transport.
- `api/app/adapters/transfer_mock.py`: deterministic quotes from airports.json + hotels fixtures; vehicle rules per `tool-contract.md` §2.3; directions pickup/dropoff/both.
- `api/app/adapters/booking_mock.py`: quote/confirm/cancel; deterministic booking ids `bk_…`, confirmation code, totals, 10-minute quote expiry; always `is_simulated: true`; never mutates booked items on context edits.

### 2.4 Orchestrator (`api/app/orchestrator/`)
- `nlu.py`: build `route_and_extract` tool schema from `intent-taxonomy.md` §4.2; call DeepSeek via OpenAI-compatible chat completions (`DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL`) with prompt containing current TripContext summary, pending clarification, `now`, `client_timezone`; parse tool args → `NluResult`; validate (enum, ISO dates, slot paths, end ≥ start, adults ≥ 1, not past); retry ×2 with validator errors; fallback `[chitchat]` after failures. `LLM_MODE=mock` rule-based stub must implement the same function contract well enough for offline tests and `evals/intent_cases.jsonl` (document known stub limitations; do not hardcode test ids/utterances).
- `derivation.py`: rules in `architecture.md` §5.3; never overwrite `user_stated`; recompute inferred/default on upstream change; record `derived_from`; provenance and `confirmed` rules.
- `invalidation.py`: dependency graph in §5.4; set `results.<cat>.status="stale"` + `stale_reason`, mark selections `needs_reconfirm`, never silently drop, never alter existing bookings (add warning + ask cancel/rebook); emit invalidation facts.
- `policy.py`: rental-car trigger table (top-down first match), transit-rich/car-friendly lists, once-per-destination `choice_presented_at_revision`, under-21/no-license/declined-drive block, family/luggage/>3-night `ground_choice_card`, transfer/car mutual exclusion per leg including `car_rental_next_day` rule. Policy may add/skip agents; never invents NLU intents.
- `planner.py`: apply slot patch (`slots` + `clear_slots` + selection refs + relative edits in `intent-taxonomy.md` §9), run derivation → policy → invalidation → required-slot gate/clarification (one question per turn, max 2 slots, pending state, answer-resume) → dispatch sub-agents in documented order, concurrent where allowed; merge results.
- `compose.py`: grounded reply using only agent `facts` + option titles/prices; stream `delta` events; quick replies from agent suggestions; out-of-scope decline + redirect; sold English copy.
- `sse.py`: SSE framing (`event:`, `data:` JSON with `v:1`), event ordering matching `api-contract.md` §3.2 (`turn_start` → `intent` → `slot_update`/`invalidation`/`clarification`/`ground_choice`?→ `card` → `delta` → `agent_status` → `turn_end`/`done`; error event recoverable). Heartbeat/keep-alive for long LLM calls; clean disconnect handling.

### 2.5 Sub-agents (`api/app/agents/`)
Implement `SubAgent.run(ctx, req, deps) -> AgentResult` for `flight`, `hotel`, `transfer`, `car_rental`, `activities`, `itinerary`, `booking` per `tool-contract.md` §2:
- build queries from TripContext, call adapters, normalize, rank (deterministic scoring in §2.2), trim to limit ≤5 (≤3 transfer, ≤6 activities), produce card + facts + quick replies + proposed_patches;
- never mutate TripContext; blocked/empty/error statuses with actionable facts/suggestions (e.g., hotel nights ≤0, car missing/under-21 driver, no results);
- flight selection key_times/key_places propagate to transfer/car/hotel derivations;
- itinerary scheduler: fixed items + pace caps + LLM free-time suggestions with template fallback; labels `kind: fixed|activity|free`;
- booking agent: quote → confirm → cancel; quote expiry; partial cancellation scopes.

### 2.6 Routers & API (`api/app/routers/`)
Exact endpoints from `api-contract.md` v1: `GET /api/v1/health`; `POST/GET/DELETE /api/v1/sessions`; `GET /api/v1/sessions/{id}/messages`; `POST /api/v1/chat/stream` (SSE); `GET/PATCH /api/v1/sessions/{id}/context`; `POST /api/v1/sessions/{id}/selections`; `GET /api/v1/profiles/{user_id}` / `PUT`; bookings quote/create/list/cancel. Pydantic request/response models mirror documented examples; optimistic concurrency via `If-Match`/revision handling if specified; consistent error envelope `{v, error:{code,message,retryable}}`.

### 2.7 Tests & evals
- `api/tests/`: unit tests for slot validation, derivation, invalidation graph, policy matrix (all 8 trigger rules + transit-rich precedence + explicit override + exclusion), clarification pending/resume, modification semantics, NLU retry/fallback (mock transport), normalizers against fixtures, adapter mock determinism, transfer pricing, booking lifecycle.
- Contract tests required by `tool-contract.md` §7: mock vs live adapter raw shape equivalence; normalized option ↔ card parity; every SSE event validates against model; every card validates against `api-contract.md` §8.
- API tests with FastAPI TestClient covering REST + SSE turn flows (happy path, missing slots clarification, refresh after modification, confirm/cancel).
- `evals/run_intent_eval.py`: loads `evals/intent_cases.jsonl`; runs NLU (default `LLM_MODE=mock` stub offline; `--live` with DeepSeek key); reports per-intent precision/recall/F1, exact multi-label match rate, slot accuracy on asserted paths, confusion list, and writes JSON report to `evals/reports/`; exit non-zero below threshold (`--min-intent-match 0.90 --min-slot-accuracy 0.85` defaults). Also include policy checks for rental trigger/exclusion cases where expected behavior is deterministic from context (optional flag `--policy`).
- `README.md` (backend section or root; lead/backend): setup with uv, run `uvicorn app.main:app --reload --port 8000`, env vars, mock vs live, tests, eval command.

**Backend DoD**
- `uv run pytest` green (unit + contract + API tests) on a clean checkout with no network and no API keys.
- Server starts with default env; `/api/v1/health` reports `expedia_mode: "mock"`, `llm_mode: "mock"` when unset.
- One chat turn produces contract-valid SSE for: flight card, hotel card, transfer card, car card, activity card, itinerary card, booking quote/confirm/cancel, clarification, invalidation/refresh, ground_choice_card.
- Shared memory works end-to-end: party size sync; hotel city/check-in/check-out derivation; transfer/car time derivation; modify date → stale results + `needs_reconfirm` selection + refresh prompt; same-turn search after modify auto-refreshes.
- Policy behaves per matrix: Iceland road trip → car proactive; Tokyo/Seoul/Singapore → no proactive car; family+luggage+>3 nights → ground choice; age <21 / no license / declined driving → blocked + transfer option; airport pickup car → arrival transfer skipped; next-day pickup → arrival transfer + hotel pickup.
- Mock data matches Expedia MCP-shaped fixtures; `EXPEDIA_MODE=live` path unit-tested with mocked transport (documented as untested against real Expedia because no key yet).
- `evals/run_intent_eval.py` runs green against mock stub and produces a human-readable report; no test-id hardcoding.
- No secrets, no `.env` in git, no temp files; `api/.env.example` complete.

## 3. Frontend M1 tasks (`web/`)

### 3.1 Scaffold
- Next.js App Router + TypeScript + Tailwind + shadcn/ui in `web/` (pnpm). `app/layout.tsx` (viewport meta, `themeColor`, viewport-fit=cover, Inter or system font, English `lang="en"`), `app/manifest.ts` (name, short_name, icons, display standalone, theme color), `public/icons/*`, minimal service worker `public/sw.js` registered safely (offline shell optional; must not cache API POST/SSE).
- `web/.env.example` (`NEXT_PUBLIC_API_BASE_URL=http://localhost:8000`), config for ESLint/typecheck, `web/README.md` with run commands.
- Mobile-first layout: max content width ~480–520px centered on desktop; safe-area padding; 44px touch targets; no horizontal overflow at 320px.

### 3.2 Types, API client, SSE hook
- `lib/types.ts`: TypeScript types mirroring every SSE event, card/option payload, TripContext, REST request/response in `docs/api-contract.md` v1. Keep field names identical (`snake_case` as API).
- `lib/api.ts`: fetch wrapper for sessions, messages, context GET/PATCH, selections, bookings quote/create/cancel/list, health; typed errors; session id stored in localStorage (new session creation); abort support.
- `lib/sse.ts` + `hooks/useChatStream.ts`: POST-based SSE streaming with `fetch` + `ReadableStream` parser handling partial frames/multi-line data, `event:` names, abort, reconnect/error state; dispatch events into messages, cards, context updates, quick replies. Unit-test parser with fragmented chunks (Vitest or node test).
- `hooks/useTripContext.ts`: fetch/refresh context, handle `slot_update`/`invalidation` events, PATCH edit.

### 3.3 Chat experience
- `app/(chat)/page.tsx`: ChatView with header (trip title from destination, status chip "Demo — simulated booking"), scrollable message list, streaming assistant bubble, typing indicator, quick-reply chips, composer (auto-grow textarea, send button, disabled while streaming, Enter to send on desktop, safe-area keyboard handling), example prompt chips on empty state (e.g., "Flights from SFO to Tokyo June 15–20 for two", "Plan a road trip in Iceland", "Family of four to Orlando for a week").
- `components/chat/MessageList.tsx`, `MessageBubble.tsx` (render markdown safely; no raw HTML injection), `TypingIndicator.tsx`, `QuickReplies.tsx`, `Composer.tsx`, `EmptyState.tsx`, `ErrorBanner.tsx`.
- Clarification rendering: when a `clarification` event arrives, show the question + option chips; user can also type an answer naturally.
- `components/chat/useAutoScroll.ts` or equivalent: keep newest content visible without fighting manual scroll.

### 3.4 Cards (`components/cards/`)
Each card renders option lists, price/currency, badges (`Cheapest`, `Fastest`, `Nonstop`, `Best value`), stale `needs refresh` state, `source: mock/live/mock_fallback` indicator where relevant, `context_revision` handling, and actions:
- `FlightCard.tsx` — route, dates/times, airline, stops, cabin, duration, price per person/total; select → POST selection; show more (page).
- `HotelCard.tsx` — name, area, stars, rating, amenities, room type, price/night + total, check-in/out.
- `TransferCard.tsx` — direction, vehicle, pickup time, airport/address, passengers/luggage, price.
- `CarCard.tsx` — vendor, car class, transmission, pickup/dropoff place & time, driver-age notice/young-driver fee, total price.
- `ActivityCard.tsx` — title, category, duration, rating, price, kid-friendly badge, date/time.
- `ItineraryCard.tsx` — day-by-day timeline with fixed items, activities, free slots (no invented prices), day headers with dates.
- `GroundChoiceCard.tsx` — car vs transfer comparison with pros/cons, from-prices, choose actions + `choose_neither`.
- `BookingCard.tsx` — quote summary items/total, quote expiry countdown, Confirm / Edit / Cancel actions, confirmed state with confirmation code, cancelled/partial-cancelled states, permanent "Demo only. No real booking or charge is made." disclaimer.
- Shared `CardShell.tsx`, `PriceTag.tsx`, `Badge.tsx`, `OptionRow.tsx`, `SkeletonCard.tsx`.

### 3.5 Trip panel & context editing (`components/trip/`)
- Mobile bottom sheet / desktop sidebar: trip summary (destination, dates, party, budget), category selections (with status `selected` / `needs_reconfirm` / `booked`), bookings list, and slot chips.
- `SlotChip.tsx`: shows value; provenance styling — `user_stated` plain, `inferred` / `default` subtle chip with label ("inferred"/"assumed") + Confirm/Edit affordance; unconfirmed chips visually distinct; `needs refresh` badge on stale categories.
- Edit sheet/dialog for key slots (origin/destination, dates, party, cabin, hotel area, driver age, etc.) → PATCH `/context` with revision; handle 409 conflict by refreshing.
- Refresh CTA ("Refresh all" / per-category) triggered by invalidation events/quick replies.
- Accessibility: labels, focus trap in sheets, aria-live for new messages/streaming, keyboard operable.

### 3.6 Styling & polish
- Tailwind design tokens; clean, restrained travel-concierge aesthetic (Odessia-inspired: calm chat-first, minimal forms); dark/light via system preference optional; loading skeletons; optimistic states where safe; avoid layout shift when cards arrive.
- All strings English; currency USD per docs; date formatting readable (e.g., "Jun 15, 2025") while sending ISO to API.

**Frontend DoD**
- `pnpm lint`, `pnpm tsc --noEmit`, `pnpm build` all pass.
- `pnpm dev` works against `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` (backend mock mode) with no console errors.
- At 390×844 and 320×568: no horizontal scroll, composer reachable, cards legible, bottom sheet usable.
- A scripted manual flow works end-to-end: empty state → free-text request for flight+hotel → cards stream in → select options → ask for transfer → ask to build itinerary → modify a date → stale badges + refresh → confirm quote → booking card confirmed → cancel booking. English-only copy verified.
- SSE parser handles split frames, multi-line data, error events, aborted streams (tested).
- Provenance chips display correctly for `user_stated`/`inferred`/`default`; confirming an inferred chip updates state; editing a slot PATCHes context and reflects invalidation.
- PWA manifest + icons present; app is installable/branded in mobile browser; service worker does not break normal dev.
- No secrets in `web/`; `web/.env.example` exists; no temp/debug files.

## 4. Integration points & sequencing

1. **Day 1 (parallel):** Backend scaffolds app + models + SSE event examples; Frontend scaffolds Next.js + types + SSE parser + component shells against `api-contract.md` examples (can use a local fixture stream while backend builds). Lead shares any contract clarifications.
2. **Day 2 (parallel):** Backend adapters/fixtures/normalizers + sub-agents + orchestrator rules + mock NLU stub; Frontend chat + cards wired to real endpoints as they land (start with `/health`, `/sessions`, then `/chat/stream`).
3. **Day 3 (parallel):** Backend REST/context/bookings/profile + tests + eval harness; Frontend TripPanel + provenance chips + booking + mobile polish; joint integration on demo flows.
4. **Handoff to QA:** Backend/frontend report file lists, run commands, known gaps; lead merges, runs smoke test, commits, then spawns GPT QA.

**API ↔ Web parity check (lead):** every event/card type in `api-contract.md` §3.1/§8 has a matching TS type and renderer; endpoints match paths/methods/status codes; error envelope consistent; CORS allows web origin; demo flow works live against mock backend.

## 5. M2 QA checklist (GPT — `gpt-6.2-sol`, fallback `gpt-6.3-astra`)

QA agent has read/run access; writes report to `docs/qa/m2-report.md` (create folder) and must not edit implementation areas except when explicitly assigned fixes. Every finding: id, severity (P0 blocker / P1 major / P2 minor / nit), area, repro steps/command, expected vs actual, evidence, suggested fix owner.

### 5.1 Static / contract review
- Compare `web/lib/types.ts` against `api/app/models/events.py` + `options.py` + `api-contract.md`; list any field/name/type drift.
- Validate live `/api/v1/sessions/{id}/context` JSON against `docs/trip-context.schema.json` (draft 2020-12) after each scripted flow (jsonschema).
- Confirm intent enum and slot paths across NLU schema, Pydantic models, schema JSON, eval dataset are identical (write a consistency script or check manually).
- Check `.gitignore` covers `.env`, `web/.env.local`, node_modules, build caches, sqlite data; `git grep` for `sk-`, `EXPEDIA_API_KEY=` values, tokens; confirm logs never print keys/PII.
- Build commands: `cd web && pnpm lint && pnpm tsc --noEmit && pnpm build`; backend `cd api && uv run pytest -q`; report all failures with full trace.

### 5.2 Backend unit & behavior tests (run + add ad-hoc checks)
- Derivation: party→room_count; hotel city/check_in/check_out from flight/selection/shared dates; transfer pickup_time +45/+30 min; car pickup +1h / dropoff −3h; user_stated not overwritten; inferred recomputed when upstream changes.
- Invalidation: edit start_date → flight+hotel+car+itinerary stale; selected option becomes `needs_reconfirm`; existing booking untouched + warning; same-turn "change date and show flights" re-runs without asking; `PATCH /context` conflict/revision semantics.
- Policy matrix: all 8 rows in `intent-taxonomy.md` §6; precedence explicit over transit-rich (Tokyo explicit car runs with note) vs rule 6 over rule 7 (Tokyo family gets transfer, not choice); once-per-destination; age <21 / no license / drives=false block with transfer fallback; transfer/car exclusion both legs; car_rental_next_day; `choose_neither`.
- NLU validation: bad enum/missing slot/end-before-start/past date → retry up to 2 then clarify/fallback; pending clarification answered next turn resumes original intent; max 2 slots per question, one question per turn.
- Mock adapter determinism: same query → identical option ids/prices ordering; different query → re-dated results; zero-result fixture behavior shows closest options/empty messaging; `EXPEDIA_MODE=live` without key forces mock + health reports it; live adapter mocked transport retry/fallback.
- Booking: quote → confirm → cancel full & partial; quote expiry (mock clock if present); simulated disclaimer flag true everywhere; no price/time invented by compose (spot-check facts vs card data; check LLM prompt grounding and mock stub).
- SSE errors: unknown session 404; malformed JSON; disconnect mid-stream cleans up; error event shape matches contract and turn ends cleanly.

### 5.3 End-to-end browser checks (Playwright, mobile viewport 390×844; also 320 width pass)
Run against `api` (mock modes) + `web` dev or built server. Script and report each flow pass/fail with screenshots:
1. Empty state → "Flights from SFO to Tokyo June 15–20 2025 for two adults" → flight card(s) stream in, prices/badges visible, select a flight → `slot_update`/selection reflected in TripPanel.
2. Follow-up "Find a 4-star hotel in Shinjuku" → hotel card; inferred chips for city/check-in/check-out show "inferred"; confirm chip; hotel area/star reflected.
3. Modify "Change departure to June 16" → stale badges on flight + hotel + transfer/itinerary if present, quick reply/refresh CTA, refresh runs searches, selections flagged `needs_reconfirm` until reconfirmed.
4. "10 days in Iceland in July, flights from Boston" → flight card + proactive car card/ask driver age; answer age 32 → car search results; explicit pickup at airport → no duplicate arrival transfer.
5. Transit-rich: "Family of four with lots of luggage going to Tokyo for a week — flights and hotel from SFO" → no proactive car card; transfer suggestion acceptable.
6. Family ground choice: "Family of 4 with 5 suitcases going to Orlando for 6 days — do we need a car or transfers?" → ground_choice_card with car vs transfer; choosing transfer suppresses car; choosing neither clears.
7. Transfer booking: "Just book the airport transfer — we don't drive." → transfer card, no car; select + confirm quote → booking card confirmed, disclaimer visible, cancel → cancelled state.
8. Full itinerary: "Plan a 5-day itinerary for Tokyo from 2025-06-15 to 2025-06-20, moderate pace" → itinerary_card day timeline with fixed items/activities/free slots, no prices on free slots.
9. Multi-intent first turn: "Find flights from SFO to Tokyo June 15-20 2025 and a 4-star hotel in Shinjuku for 2 adults." → both cards in one turn, natural single reply.
10. Clarification: "Fly to Portland next Friday." → asks origin/which Portland (options), answering resolves and continues; "Find me a hotel." → asks city/dates.
11. Booking: after selections, "Book it." → quote card with total, expiry, Confirm/Edit/Cancel; Confirm → confirmation code; partial cancel one item preserves others; modify booked item prompts cancel-and-rebook, does not mutate booking.
12. Mobile layout: 320×568 no horizontal overflow on long cards/itinerary/booking; composer stays usable above keyboard; bottom sheet scrolls; touch targets ≥44px; text contrast/spacing readable; aria-live announces streaming (spot-check with DOM/accessibility snapshot).
13. Out-of-scope/mixed: "Can you write me a poem?" → polite decline; "Book flights to Rome and write my essay" → flight part served, essay declined.
14. SSE robustness: throttle network / kill backend mid-stream → error UI with retry, no stuck spinner, composer re-enabled.

### 5.4 Intent eval (`evals/run_intent_eval.py` + `evals/intent_cases.jsonl`)
- Run offline `LLM_MODE=mock`: verify harness executes all 100 cases, schema-validates output, report includes per-intent P/R/F1, exact-match, slot accuracy, missed cases; check no hardcoded utterance/id routing in stub (grep).
- If a live DeepSeek key is provided by Jordan via env: run `--live --report evals/reports/live.json`; report metrics vs thresholds (target ≥90% exact multi-label match, ≥85% asserted slot accuracy) with failure list grouped by type. If no key, mark live eval NOT RUN (blocked by missing key) and state mock-stub score is not a model quality signal.
- Spot-check dataset coverage labels/slot values vs taxonomy (no invalid intents/slot paths) with a small validation script; report any schema drift.

### 5.5 Review focus / code review
- Orchestrator/policy correctness against `intent-taxonomy.md` §6–§7; edge cases: "Tokyo explicit car request" must run with note; "family to Tokyo" must not show ground choice; car next-day pickup transfer timing.
- Compose grounding: enforced by prompt + mock/live; check any hardcoded claims; ensure no ungrounded prices/times/dates; all displayed dates/times come from options/facts/context.
- Frontend state: revision mismatch/409 handling; stale card actions disabled or trigger refresh; double-submit prevention; abort on unmount; scroll behavior; XSS (markdown rendering escape); fetch timeout/error states.
- Accessibility: semantic roles, labels, focus order, modal focus trap, aria-live, color not sole status cue.
- Performance: 100+ message scroll, card image/icon budget, SSE delta batching; no obvious re-render loops.
- Secrets & env docs: `.env.example` matches `architecture.md` §8 exactly; no key in client bundle (`grep -R "sk-\|EXPEDIA_API_KEY" web/.next`).

### 5.6 QA Exit gate
- Report all findings, then gate: **Pass** = no P0/P1 open, all core flows pass, tests/lint/build green, eval harness sane (live eval pending key is a documented external blocker, not a failure); **Conditional** = only P2/nits or key-blocked live Expedia/DeepSeek paths; **Fail** = any P0/P1. Lead decides fixes owners (frontend/backend/main brain), reruns QA for changed areas.

## 6. Known risks & assumptions to verify in M2

- Live Expedia path cannot be tested without `EXPEDIA_API_KEY`; fixture shape fidelity relies on the M0 contract and Expedia MCP README examples — backend must keep raw mock payloads close to the live schema so switching is low-risk.
- Live DeepSeek NLU/compose cannot be evaluated until Jordan provides `DEEPSEEK_API_KEY`; mock stub is only for offline determinism and must not be tuned to specific eval ids.
- Expedia coverage is strongest for international hotels/flights; demo flows should feature supported routes (SFO–Tokyo etc.). Rural destination data (Iceland activities/cars) is synthetic mock and must be labelled `source: mock`.
- Timezone/date handling: relative dates need `client_timezone` + server `now` in the NLU prompt; tests must freeze/override `now` to be deterministic.
- Shared working tree: frontend/backend may run servers on ports 3000/8000; no conflicts if ownership rules followed. Lead must review diffs before committing.
