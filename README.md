# Night Watch: real-time fraud rule engine

Byte City AI Hackathon (RUET CSE Fest 2K27), Mission 01. This is an HTTPS service that takes a night's banking events, puts them back in order, keeps the ledger, compiles the risk desk's spoken English rules into exact rules, and returns one decision per event.

## Endpoints
- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` takes one event (Problem Statement §7) and returns one response (§8).

## Tech stack
- Python 3.12, FastAPI, uvicorn. It runs as a single process with a single worker, and all state is in memory per `session_id`.
- It has no database. Nights are isolated and short-lived, and one in-memory process keeps balances strictly consistent.

## How it works
| Module | Role |
|---|---|
| `nightwatch/validate.py` | Request validation and 400 codes: MALFORMED_JSON, MISSING_FIELD, INVALID_FIELD, UNKNOWN_TYPE. UNKNOWN_SESSION and UNKNOWN_ACCOUNT are checked in `app.py`. |
| `nightwatch/session.py` | Per-night sequencer and pipeline. Events are processed strictly in `seq` order. Early events wait in a buffer while their HTTP request stays open. A missing seq is given up after `gap_timeout_ms`, and a late copy of it gets 409 STALE_SEQ. A duplicate replays the stored response exactly, even after a rules change or a 422. The same seq with a different payload gets 409 PAYLOAD_MISMATCH. The money pipeline follows §10.2: money in, frozen account, funds, rules, hold capacity per Dhaka hour, freeze, then apply. Analyst verdicts release or capture holds (INTERNAL transfers credit the receiver) and mark payees as confirmed fraudsters. |
| `nightwatch/features.py` | Every keyword-table feature is declared as data (event types, key, window, whether the current event counts, filter, aggregator) and computed from the night's full history. Built-in facts live here too. |
| `nightwatch/evaluator.py` | Strict-typed operators. Missing facts are false, except for `is_missing`. Booleans are never numbers. `contains_any` uses NFC normalisation and lower-casing. |
| `nightwatch/compiler.py` | A **deterministic rule compiler** that turns English text into compiled rules (described below). |
| `nightwatch/llm.py` | An optional Gemini fallback, used only when `GEMINI_API_KEY` is set and the parser cannot read a text. |

### Rule compiler (the AI part)
The desk's conventions (Rule Language §1.7) make the language closed: numbers are written in digits, open values are in quotes, boundary words and outcome words are fixed, and grouping is explicit. The compiler works in five steps:
1. It protects the atoms: quoted values, parentheses, lists of event kinds ("transfers, MFS cash-outs, card payments or bill payments"), value lists, and "including this one" phrases.
2. It extracts the outcome (decision, reason, freeze, stop) from its fixed words, whether the outcome comes first or last.
3. It splits the condition into `all` / `any` / `not` groups using "both … and", "either … or", "N things:", "any one of these:" and "it is not the case that".
4. It maps each leaf to a keyword. It scores every keyword-table feature on event kinds, aggregation (count, sum, max, distinct, latest, minutes since), key (account, customer, card, device, payee), window, inclusion of the current event, and filter. Built-ins and event fields are matched by their meanings.
5. Anything the table does not define, such as a risk score or a window the table doesn't have, becomes an `undefined.*` fact that always reads as missing, as the spec requires.

Compiled rules are cached by their text. The tests in `tests/test_compiler*.py` hold 60 phrasings written to the §1.7 conventions, including the Night 0 rules, which compile exactly to the JSON in the Rule Language document.

## Decision semantics (per official clarification)
- If several rules match, the strictest decision wins: DECLINE > HOLD > APPROVE.
- `reason_codes` holds the reasons of the matched rules whose decision is the winning one, in evaluation order. If there are none, it is `["NONE"]`.
- A duplicate is the same `session_id`, `seq` and payload. `received_at` may differ and is ignored in the comparison.

## Setup and running
```bash
pip install -r requirements.txt
uvicorn nightwatch.app:app --host 0.0.0.0 --port 8000 --workers 1
# tests (with the server running)
python tests/test_compiler.py && python tests/test_compiler2.py
python tests/test_service.py
python tests/replay.py path/to/Night_Watch_Night_0.json
```
Optional: set `GEMINI_API_KEY` (and `GEMINI_MODEL`, default `gemini-2.5-flash`) to turn on the LLM fallback.

## Deployment
It runs on Render as a free web service (`render.yaml`, or the `Dockerfile` for any container host) with **one** worker, because state is in memory. An external uptime monitor pings `/health` every 5 minutes so the free instance never sleeps.

## AI tools used and credits
- Built with **Claude Code** (Anthropic, Claude Opus 5.5) as the AI coding assistant. The team reviewed the code and can explain all of it.
- Optional runtime fallback: Google **Gemini API** (only if a key is configured).
- Libraries: FastAPI, Starlette, uvicorn, pydantic (MIT/BSD licences).
