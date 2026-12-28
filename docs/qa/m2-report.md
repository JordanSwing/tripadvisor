# M2 QA Report

**Repository:** `/Users/jordan/Documents/workspace/tripadvisor`  
**Requested HEAD:** `8dd5657`  
**Reviewed HEAD:** `8dd5657`  
**Review date:** 2026-12-28  
**Reviewer:** M2 QA (GPT)

## Environment and commands

- macOS on Apple Silicon; Python 3.12 environment under `api/.venv`; Node/npm; Next.js 16.5.3; Chromium installed by Playwright 1.66.1.
- Temporary API database: `/tmp/ta_m2.db` and isolated probe databases under `/tmp`; no repository database was used.
- Required commands:

```text
cd api && uv run pytest -q
cd web && npm run tsc && npm run lint && npm run build
cd api && uv run python ../evals/run_intent_eval.py --report ../evals/reports/mock.json
```

- Browser launch used:

```text
cd api && DATABASE_URL="sqlite:////tmp/ta_m2.db" LLM_MODE=mock EXPEDIA_MODE=mock uv run uvicorn app.main:app --port 8000
cd web && NEXT_PUBLIC_API_BASE_URL="http://127.0.0.1:8000" npm run dev -- -p 3000
```

- Schema probe used a temporary `/tmp/m2_probe.py` and `uv run --with jsonschema`; it fetched `GET /api/v1/sessions/{id}/context` after flight, hotel, transfer, activities, itinerary, Iceland car, and PATCH flows and validated with `Draft202012Validator` and `FormatChecker`.

## Summary scorecard

| Severity | Open count |
|---|---:|
| P0 blocker | 0 |
| P1 major | 4 |
| P2 minor | 4 |
| Nit | 2 |

**Exit gate: Fail.** M1 §5.6 defines Fail when any P0/P1 remains open. The browser cannot create a session with the mandated host/origin combination, and the offline intent harness is below its stated target metrics. Live DeepSeek and live Expedia remain external blockers and are documented below.

## Detailed findings

| ID | Severity | Area | Repro / evidence | Expected vs actual | Suggested owner |
|---|---|---|---|---|---|
| M2-001 | P1 | Browser integration / CORS | Start exactly as in Environment, then open `http://127.0.0.1:3000/` in Chromium. Browser console reports: `Access to fetch at 'http://localhost:8000/api/v1/sessions' from origin 'http://127.0.0.1:3000' has been blocked by CORS policy`. The frontend default in `web/lib/api.ts` is `http://localhost:8000`; backend default `CORS_ORIGINS` is `http://localhost:3000`. | Expected the mandated local frontend/backend setup to create a session and run flow 1. Actual session creation fails before chat. Evidence: [m2-empty-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2-empty-390.png), [m2-flight-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2-flight-390.png). | Frontend/backend integration owner |
| M2-002 | P1 | Intent eval / NLU | `cd api && uv run python ../evals/run_intent_eval.py --report ../evals/reports/mock.json` | Expected the M1 harness to meet the stated offline thresholds (`intent_exact >= 90%`, `slot_accuracy >= 85%`) and provide a sane calibration report. Actual: `mode=mock cases=100 intent_exact=80.0% slot_accuracy=62.1% assertions=248 misses_intent=20`. The harness did execute all 100 cases and reports metrics, but this is below target. It is not evidence about DeepSeek model quality. | Backend/NLU owner |
| M2-003 | P1 | Contract typing / web | Inspect `web/lib/types.ts` against `docs/api-contract.md`, backend card payloads, and `api/app/models/context.py`. | Expected typed mirrors for every event, card, option, REST body, error, and TripContext field. Actual `Card`, `SSEEvent`, `TripContext` results/selections/ground plan/pending, and `Message.suggestions` use broad `any`, `Record<string, ...>`, or `string`; there are no discriminated event/card/option types. This permits documented drift to compile. `TripContext` also omits the optional `user_id` field and does not encode the documented enums or slot shapes. | Frontend owner |
| M2-004 | P1 | Booking idempotency | In an API TestClient flow, create a quote, then call `POST /api/v1/sessions/{id}/bookings` twice with the same `idempotency_key`. Inspect `api/app/orchestrator.py:create_booking`; `idempotency_key` is accepted but unused. | Expected repeated submission with the same key to return the original booking. Actual each call can create a new `bk_...` booking. This defeats the documented booking idempotency guarantee and creates a double-submit risk. | Backend owner |
| M2-005 | P2 | Taxonomy consistency | Run the consistency script described below. | Backend `ALLOWED_PATHS` has exact parity with the 48 schema slot paths. The taxonomy has 44 slot paths, omits `activities.dates`, `flight.destination_airport`, `flight.origin_airport`, `hotel.amenities`, `itinerary.day_count`, and `shared.flexible_dates`, and includes non-slot paths `ground_plan.car_trigger` and `pending.clarification`. | Lead / contract owner |
| M2-006 | P2 | Policy / NLU clarification | Test `Family of four with lots of luggage going to Tokyo for a week — flights and hotel from SFO`. The ad hoc behavior probe printed events ending in `clarification` and no `ground_choice_card` or transfer card. | Expected transit-rich precedence to suppress car/ground choice and allow transfer-oriented planning. Actual the mock NLU misses the required return date for “a week” without an explicit start date parse in this wording, so the request stops at clarification. | Backend/NLU owner |
| M2-007 | P2 | NLU validation and retry | Review `api/app/nlu.py:route_and_extract` and `TOOL_SCHEMA`; send malformed live tool output through a mocked transport or inspect the route. | Expected Pydantic validation of enum, date, slot path, date ordering, past dates, and retry up to two times before clarification/fallback. Actual live mode parses JSON and computes a result without Pydantic validation/retry. Live failures fall directly to the mock extractor. | Backend/NLU owner |
| M2-008 | P2 | SSE robustness | Review `api/app/main.py:chat_stream` and `web/lib/api.ts`; kill the API during a stream or abort the browser request. | Expected an SSE error event followed by `done`, cleanup, context/message reload, and retry UI. Actual server generation is synchronous before the stream starts, there is no heartbeat, no disconnect handling, and the frontend displays a generic error but has no retry action. | Backend/frontend owners |
| M2-009 | Nit | Security / secrets | `git grep -n -I -E 'sk-|EXPEDIA_API_KEY=|DEEPSEEK_API_KEY=|Bearer ...'`; scan `web/.next` for actual values. | No committed key or token value was found. `.gitignore` covers `.env`, `web/.env.local`, node modules, `.next`, Python caches, and `api/data`. Matches were documentation and empty `.env.example` assignments only. Generated `.next` metadata contains the literal string `EXPEDIA_API_KEY` only as a dependency file listing/search artifact; no value was present. | None / maintain |
| M2-010 | Nit | Test warning | `cd api && uv run pytest -q` | 11 tests pass, with one `StarletteDeprecationWarning` about the installed `httpx` compatibility. No test failure. | Backend maintenance |

## Test results

| Area | Result | Evidence |
|---|---|---|
| Backend pytest | **PASS**: 11 passed, 1 deprecation warning in 3.71s | `cd api && uv run pytest -q` |
| TypeScript | **PASS** | `cd web && npm run tsc` |
| ESLint | **PASS** | `cd web && npm run lint` |
| Web production build | **PASS** | `cd web && npm run build` |
| Mock intent eval | **FAIL target / harness runs**: 100 cases; 80.0% intent exact; 62.1% slot accuracy; 248 assertions | `cd api && uv run python ../evals/run_intent_eval.py --report ../evals/reports/mock.json` |
| Live DeepSeek eval | **NOT RUN** | No `DEEPSEEK_API_KEY` available; external blocker. Mock score is not model quality. |
| Live Expedia | **NOT RUN** | No `EXPEDIA_API_KEY` or live MCP service available; external blocker. |
| API schema probe | **PASS** for fetched contexts | Flight, hotel, transfer, activities, itinerary, Iceland car, and PATCH flow contexts validated against `docs/trip-context.schema.json` draft 2020-12. |
| PATCH conflict | **PASS** | Stale `base_revision` returned HTTP 409 `revision_conflict` with current context in `error.details`; current revision PATCH returned 200. |
| Booking quote/decline/confirm/cancel | **PASS for tested happy paths** | Quote 200; `card_last4=0002` returned 402 `payment_declined`; normal confirm 201; cancel 200. Idempotency was not honored and remains M2-004. |
| Playwright 390px | **FAIL core integration** | Page loaded with no horizontal overflow, but session creation and flight flow failed due to CORS. |
| Playwright 320px | **FAIL core integration** | Page loaded with `scrollWidth=320`, but session creation and flight flow failed due to CORS. |

### Browser flow table

All 14 flows in M1 §5.3 were attempted at the level allowed by the CORS failure. The browser could render the shell at both widths, but no session could be created, so application flows could not be completed.

| # | Flow | Result | Notes |
|---:|---|---|---|
| 1 | Empty state, flight search, select flight, TripPanel | **Fail** | Blocked by M2-001 before session creation. |
| 2 | Hotel follow-up, inferred chips, confirm chip | **Untested / blocked** | Blocked by M2-001. |
| 3 | Modify date, invalidation, refresh | **Untested / blocked** | API behavior was probed separately; browser path blocked. |
| 4 | Iceland proactive car, driver age, airport pickup exclusion | **Untested / blocked** | API showed proactive car card plus clarification; browser blocked. |
| 5 | Tokyo transit suppression | **Untested / blocked** | API policy code review showed transit precedence; browser blocked. |
| 6 | Orlando ground choice and choices | **Untested / blocked** | API probe emitted `ground_choice_card`; browser blocked. |
| 7 | Transfer booking quote/confirm/cancel | **Untested / blocked** | API lifecycle passed basic path; browser blocked. |
| 8 | Full itinerary | **Untested / blocked** | API emitted itinerary card; browser blocked. |
| 9 | First-turn flight + hotel multi-intent | **Untested / blocked** | Browser blocked. |
| 10 | Clarification and pending resume | **Untested / blocked** | Browser blocked; static review found incomplete pending/retry validation. |
| 11 | Booking, partial cancel, booked-item modification | **Untested / blocked** | Basic API booking passed; idempotency and booked edit need fixes. |
| 12 | 320px layout, composer, bottom sheet, aria-live | **Partial** | Shell had no horizontal overflow at 320px and composer existed. Functional and accessibility interaction was blocked. |
| 13 | Out-of-scope and mixed request | **Untested / blocked** | Browser blocked. |
| 14 | SSE throttle/kill backend/error UI | **Untested / blocked** | Static review found no retry action and weak disconnect handling. |

## Contract and schema consistency

### TripContext schema

The API contexts produced by the temporary TestClient script validated successfully against `docs/trip-context.schema.json` using `Draft202012Validator` with `FormatChecker`. The tested sequence covered:

- Flight search
- Hotel search and shared inferred hotel slots
- Transfer quote
- Activities search
- Itinerary generation
- Iceland planning and proactive car card
- Context PATCH and revision conflict

The context implementation's `ALLOWED_PATHS` contains the same 48 slot paths as the schema. The schema itself is stricter and more complete than the TypeScript representation.

### Intent and slot drift

Consistency command:

```text
cd /Users/jordan/Documents/workspace/tripadvisor && python3 - <<'PY'
# Load docs/trip-context.schema.json, extract section properties,
# compare to api/app/models/context.py ALLOWED_PATHS,
# compare backtick slot paths in docs/intent-taxonomy.md,
# and validate intents in evals/intent_cases.jsonl.
PY
```

Output:

```text
paths schema/backend/taxonomy 48 48 44
backend_missing []
backend_extra []
taxonomy_unknown ['ground_plan.car_trigger', 'pending.clarification']
schema_not_in_taxonomy ['activities.dates', 'flight.destination_airport', 'flight.origin_airport', 'hotel.amenities', 'itinerary.day_count', 'shared.flexible_dates']
eval cases/intents 100 ['activities', 'cancel_booking', 'car_rental', 'chitchat', 'confirm_booking', 'flight', 'hotel', 'itinerary', 'modify_trip', 'out_of_scope', 'transfer'] invalid []
```

The 100 eval cases contain only valid intent labels. The slot taxonomy and schema catalogue need to be reconciled before generating strict client types or adding contract tests.

### Web type drift

`web/lib/types.ts` compiles, but it is not a contract mirror:

- `TripContext.shared`, each category, `results`, `selections`, `ground_plan`, and `pending` are broad records or `any` instead of documented field types and enums.
- `Card.options`, `days`, `choices`, `items`, and `Message.suggestions` are `any[]`; `SSEEvent` is an open string/index-signature object rather than the documented event union.
- The optional context `user_id` field is absent.
- REST request/response and error envelope types are not represented in this file.
- The frontend accepts arbitrary card fields, so backend payload drift can pass TypeScript and fail at runtime.

## Backend behavior and code review

### Passed probes

- Derivation populated hotel city/dates, room count, transfer airport/time/passengers, car pickup/dropoff and car class while preserving `user_stated` values in the tested path.
- Date PATCH returned 409 on stale revision and 200 on current revision.
- Date change invalidated `flight`, `hotel`, `car_rental`, and `itinerary` in the tested context.
- Same-turn Iceland request emitted both a car card and a flight card, though it also emitted a clarification for missing driver age.
- Orlando family/luggage flow emitted a `ground_choice_card` with car and transfer choices.
- Under-21 car flow suppressed a car card and emitted a blocked agent fact.
- Mock quote, payment decline `0002`, confirm, and full cancel paths returned expected status families and `is_simulated: true` booking cards.
- Stale selection quote was rejected with `409 selection_invalid`.
- Health with no keys reported `expedia_mode: mock` and `llm_mode: mock`.
- SQL access uses SQLModel expressions or fixed `SELECT 1`; no user text is interpolated into SQL in the reviewed code.

### Risks found in review

- NLU mock extraction is regex-based and does not implement the documented two-retry Pydantic validation loop. Live extraction also lacks the required validation/retry layer.
- `client_message_id` is accepted by the chat request but duplicate-message idempotency is not implemented.
- Booking `idempotency_key` is accepted but ignored, causing duplicate bookings on repeated requests.
- The live Expedia adapter sends the API key in the `key` header, but the real upstream contract could not be verified without the external service. No live smoke test ran.
- Compose replies are generated by hardcoded string assembly in the current implementation. The tested strings reference card-derived counts/prices in some paths, but the required agent `facts`/option-only grounding architecture is not implemented as a separate guard.
- In the itinerary implementation, free-time labels are generated from destination context and do not contain prices; this spot check passed.
- Markdown is not currently rendered as HTML; the message view uses text nodes and `whitespace-pre-wrap`, which avoids raw HTML injection in the reviewed path.
- Accessibility basics are partly present: `role="alert"`, an `aria-label` on the composer/send/close controls, and `aria-live="polite"` on the message list. Modal focus trapping, explicit dialog semantics, and automated accessibility checks were not present or not tested.
- Select buttons are disabled while `busy` and stale cards are disabled in the UI, but duplicate request protection is not complete because server idempotency is absent.

## Security

- `.gitignore` covers root `.env`, `.env.local`, `web/.env.local`, `web/.env`, `node_modules`, `web/node_modules`, `web/.next`, Python caches, `api/data`, and eval reports.
- `git grep` found only empty example assignments and documentation references for `DEEPSEEK_API_KEY` and `EXPEDIA_API_KEY`; no key-like value, bearer token, or `sk-...` secret was found.
- No actual secret value was present in the client build. The broad generated metadata scan matched the literal environment variable name in a Next dependency listing, not a value.
- Default CORS is restricted to `http://localhost:3000`, but this caused the M2 browser failure when the page was served from `127.0.0.1`. The configuration should be made consistent with documented startup behavior or the frontend default should use the same host.
- Reviewed SQL queries are parameterized SQLModel expressions or fixed SQL. No user message content is inserted into SQL.
- No logs in the reviewed code print API keys or full user PII. Logging/observability is minimal compared with the architecture requirement.

## Live-eval and live-Expedia blockers

- **DeepSeek live eval:** NOT RUN. `DEEPSEEK_API_KEY` was not available. Per M1 §5.4, the mock score is an offline stub calibration and must not be treated as model quality.
- **Expedia live path:** NOT RUN. `EXPEDIA_API_KEY` and a reachable `EXPEDIA_MCP_BASE_URL` were not available. Adapter fallback and normalization were reviewed statically only.

## Exit gate

**FAIL.** The repository has no P0, but it has four open P1 findings. The most immediate blocker is M2-001: the mandated local browser setup cannot create a session because the default frontend and backend hosts disagree. The mock intent harness also reports 80.0% exact intent and 62.1% slot accuracy against the stated offline targets. Core API probes and all required build/test commands otherwise completed successfully. The lead should fix M2-001 through M2-004 and rerun the browser flows, intent eval, and booking idempotency checks before requesting an M2 re-review.
