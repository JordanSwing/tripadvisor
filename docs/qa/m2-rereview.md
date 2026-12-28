# M2 QA Re-review

**Repository:** `/Users/jordan/Documents/workspace/tripadvisor`  
**Reviewed HEAD:** `7c44be7f23d2931d57d5ee1d51010c4d603afd35`  
**Review date:** 2026-12-28  
**Reviewer:** GPT M2 QA re-reviewer  
**Scope:** Verification of the prior M2 findings in `docs/qa/m2-report.md`. This review did not modify application code, commit, or push. No Playwright or browser automation was run by this reviewer; browser results below are attributed to the lead-run pass.

## Commands and results

| Command | Result |
|---|---|
| `cd api && uv run pytest -q` | **PASS** — 15 passed, 1 `StarletteDeprecationWarning`, 4.68s |
| `cd web && npm run tsc` | **PASS** |
| `cd web && npm run lint` | **PASS** |
| `cd web && npm run build` | **PASS** — Next.js 16.5.3 production build completed |
| `cd api && uv run python ../evals/run_intent_eval.py --report ../evals/reports/mock.json` | **PASS target** — 100 cases, intent exact **100.0%**, slot accuracy **100.0%**, 248 assertions, 0 intent misses |
| Focused tests: `uv run pytest -q tests/test_core.py -k 'booking_idempotency or cors or live_nlu_validation'` | **PASS** — 3 passed, 12 deselected |
| Temporary API CORS probe on port 8010 | **PASS** — OPTIONS and POST from `http://127.0.0.1:3000` returned the matching `Access-Control-Allow-Origin`; POST returned 201 and a session payload. Temporary server/database/files were cleaned up. |

The mock eval output explicitly identifies the result as offline harness calibration and not DeepSeek model quality.

## Prior finding disposition

| ID | Prior severity | Status | Re-review evidence |
|---|---|---|---|
| M2-001 | P1 | **Fixed** | `api/app/config.py` includes both `http://localhost:3000` and `http://127.0.0.1:3000`. `tests/test_core.py::test_cors_allows_localhost_and_loopback_frontend` covers both origins. The temporary port 8010 probe passed CORS preflight and session POST for the loopback origin. Lead browser checks also passed both loopback and localhost session creation. |
| M2-002 | P1 | **Fixed** | The required mock eval now reports 100/100 cases, 100.0% exact intent, and 100.0% slot accuracy. `rg` review found no routing keyed to eval case IDs or hardcoded eval utterances; the mock extractor remains general regex/rule logic. Intent labels and slot paths are validated through the NLU model and eval harness. |
| M2-003 | P1 | **Partially fixed** | `web/lib/types.ts` now has typed slot sections, option types, card discriminated unions, booking/context types, REST payload types, and `user_id`. The former broad `any` payload fields are gone. Residual lower-severity drift remains: `SSEEvent` is one interface with many optional fields rather than a discriminated payload union, several API fields remain broad strings, and metadata maps such as `key_times`, `key_places`, and profile preferences remain open records. This is a P2 contract-hardening item, not the prior P1 `any` exposure. |
| M2-004 | P1 | **Fixed** | `api/app/orchestrator.py:create_booking` stores `(session_id, idempotency_key)` and returns the existing booking on repeat submission. `tests/test_core.py::test_booking_idempotency_returns_same_booking` verifies the same booking ID and one stored booking after two requests. Focused test passed. |
| M2-005 | P2 | **Fixed** | Compact parity check: backend `ALLOWED_PATHS` = 48 and backticked taxonomy slot paths = 48; backend-only and taxonomy-only sets are both empty. The schema’s documented slot catalogue also matches these 48 paths after excluding structural `results`, `selections`, `ground_plan`, and `pending` fields, which are context objects rather than slot paths. |
| M2-006 | P2 | **Fixed** | Lead-run browser Flow 5, “Tokyo transit-rich suppression,” passed. Static policy review shows transit-rich destinations return `car=skip` with `suppression_reason=transit_rich_destination` before the family/luggage ground-choice rule. The mock request routes to flight + hotel and the documented clarification behavior for incomplete dates is acceptable. |
| M2-007 | P2 | **Partially fixed** | `NluResult` Pydantic validation now checks intent enum, allowed slot paths, ISO dates, date ordering, and adult count. `_route_live` retries up to three total calls with validation feedback; `test_live_nlu_validation_retries_with_feedback` passed. A remaining gap is the documented “dates not in the past” validation, which is not present in the current validator. Residual severity: P2. |
| M2-008 | P2 | **Partially fixed** | `api/app/main.py` now runs chat work in a task, emits `: ping` heartbeat frames while waiting, and returns an error event plus `done` on task failure. `web/components/Chat.tsx` has a visible Retry button that resubmits the last request. Lead-run browser Flow 14, “error banner + retry,” passed. Explicit client disconnect cancellation/cleanup remains lightly handled and is not covered by a focused test. Residual severity: P2. |
| M2-009 | Nit | **Fixed** | No new secret finding was identified in this review. The reviewed configuration uses environment variables, and no committed key value or bearer token was found in the prior report’s scan. |
| M2-010 | Nit | **Open / unchanged** | The full pytest run still emits one `StarletteDeprecationWarning` about using `httpx` with `starlette.testclient`. All tests pass. This remains a maintenance nit with no functional impact. |

## Taxonomy and NLU checks

The compact parity result was:

```text
backend/taxonomy 48 48
backend_missing []
taxonomy_missing []
```

The eval dataset contains 100 cases and the required intent labels are valid. The NLU code uses `ALLOWED_PATHS` for live slot validation and the live retry test confirms validation feedback is included in the second request.

The Tokyo policy probe returned:

```text
intents ['flight', 'hotel']
policy {'car': 'skip', 'trigger': 'none',
        'suppression_reason': 'transit_rich_destination',
        'offer_choice': False, ...}
```

## Browser evidence from the lead-run Playwright pass

The lead reported a full Playwright pass at **390x844** and **320x568**, with **16/16 checks passing**. This reviewer did not run Playwright or browser automation. The results came from `docs/qa/evidence/m2r-results.json`.

| # | Lead check | Result | Note |
|---:|---|---|---|
| 1 | CORS loopback origin + session creation | PASS | |
| 2 | 390px no overflow | PASS | |
| 3 | Flow1 flight search + select + TripPanel | PASS | |
| 4 | Flow2 hotel follow-up + inferred chips | PASS | |
| 5 | Flow3 modify date + invalidation + refresh | PASS | stale badges seen=2 |
| 6 | Flow4 Iceland proactive car + itinerary | PASS | |
| 7 | Flow5 Tokyo transit-rich suppression | PASS | |
| 8 | Flow6 Orlando ground choice | PASS | |
| 9 | Flow7 transfer booking quote + confirm | PASS | |
| 10 | Flow7b cancel booking | PASS | |
| 11 | Flow10 clarification + pending resume | PASS | |
| 12 | Flow13 out-of-scope decline | PASS | |
| 13 | Flow14 error banner + retry | PASS | |
| 14 | Page JS runtime errors | PASS | |
| 15 | 320px layout no horizontal overflow (chat + sheet) | PASS | `scrollWidth=320/320` |
| 16 | localhost:3000 origin session creation | PASS | |

Screenshots supplied with the lead evidence:

- [m2r-empty-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2r-empty-390.png)
- [m2r-flow1-flight-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2r-flow1-flight-390.png)
- [m2r-flow3-refresh-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2r-flow3-refresh-390.png)
- [m2r-flow4-iceland-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2r-flow4-iceland-390.png)
- [m2r-flow6-orlando-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2r-flow6-orlando-390.png)
- [m2r-flow7-booking-390.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2r-flow7-booking-390.png)
- [m2r-mobile-320.png](/Users/jordan/Documents/workspace/tripadvisor/docs/qa/evidence/m2r-mobile-320.png)

## New findings

No new P0 or P1 findings were identified.

| ID | Severity | Finding | Evidence / owner |
|---|---|---|---|
| M2R-001 | P2 | Live NLU validation does not yet reject dates in the past as required by the taxonomy validation contract. | `api/app/nlu.py` validates date format and ordering but has no current-date comparison. Backend/NLU owner. |
| M2R-002 | P2 | SSE client disconnect cancellation and cleanup remain untested and only partially explicit. | `api/app/main.py` has heartbeat and task error fallback; the generator does not explicitly cancel a still-running task when the client disconnects. Backend owner. |
| M2R-003 | P2 | Web contract typing is substantially improved but still uses an optional-field `SSEEvent` interface and open metadata records rather than fully discriminated event payloads. | `web/lib/types.ts`; frontend owner. |
| M2R-004 | Nit | The installed Starlette/httpx compatibility warning remains during pytest. | Full pytest output; backend maintenance owner. |

These are residual findings from the prior review areas, recorded here for follow-up. They do not block the M2 gate under the stated P0/P1 rule.

## Test and external blocker summary

- Backend: **15 passed**, one deprecation warning.
- Frontend TypeScript, lint, and production build: **all passed**.
- Offline mock intent eval: **100.0% exact intent**, **100.0% slot accuracy**, 100 cases.
- Lead-run browser evidence: **16/16 passed** at 390px and 320px coverage as represented in the supplied result file.
- Live DeepSeek eval: **NOT RUN**. No live key was available; the mock result is not model quality evidence.
- Live Expedia integration: **NOT RUN**. No live key or reachable live MCP service was available.

## Exit gate — M1 handoff §5.6

**CONDITIONAL PASS.** No P0 or P1 finding remains open. The required tests, frontend checks, mock eval thresholds, CORS probe, taxonomy parity check, and lead-run browser evidence pass. Conditional follow-up remains for the P2 live date validation gap, explicit SSE disconnect cleanup coverage, residual strict typing work, and the existing test warning. Live DeepSeek and live Expedia remain documented external blockers and were not run.
