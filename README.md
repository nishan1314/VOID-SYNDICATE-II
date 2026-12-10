<div align="center">

# 🌙 Night Watch
### A real-time fraud rule engine for Byte City Bank

**Byte City AI Hackathon · RUET CSE Fest 2K27 · Mission 01**

[![Live](https://img.shields.io/badge/live-void--syndicate--ii.onrender.com-2ea44f)](https://void-syndicate-ii.onrender.com/health)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-single%20worker-009688)
![Night 0](https://img.shields.io/badge/Night%200-7%2F7%20exact-brightgreen)
![Simulator](https://img.shields.io/badge/random%20nights-3000%20clean-brightgreen)

**Base URL:** `https://void-syndicate-ii.onrender.com` · `GET /health` · `POST /decide`

</div>

---

## Contents
1. [What problem this solves](#1-what-problem-this-solves)
2. [API](#2-api)
3. [Architecture](#3-architecture)
4. [How each requirement is handled](#4-how-each-requirement-is-handled)
5. [The rule compiler (English → exact rules)](#5-the-rule-compiler-english--exact-rules)
6. [Running locally](#6-running-locally)
7. [Testing everything](#7-testing-everything)
8. [Deployment](#8-deployment)
9. [Configuration](#9-configuration)
10. [Project layout](#10-project-layout)
11. [AI tools used and credits](#11-ai-tools-used-and-credits)

---

## 1. What problem this solves

All night, a grader streams banking events to our API: logins, SIM swaps, transfers, cash-outs, card payments, salary credits, analyst verdicts and rule changes. For **every** event the service must:

1. **Put it back in order.** Events arrive late, twice, out of order, or never.
2. **Keep the bank's state for that night.** That means balances, holds, freezes and the full history.
3. **Read the live rules, which are written in plain English**, turn each one into an exact rule, and evaluate it. The rules can be replaced mid-night.
4. **Return the one correct answer** synchronously, within 8 seconds.

There is exactly one correct response to every event, so the engine is built to be **deterministic, strict and impossible to crash**.

---

## 2. API

| Method | Path | Returns |
|---|---|---|
| `GET` | `/health` | `{"status":"ok"}` |
| `POST` | `/decide` | One response per event (below) |
| `GET` | `/debug/crosscheck` | Diagnostics for the optional Gemini cross-check (not graded) |

**Money event response**
```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {"f.mins_since_sim_swap": 15, "counterparty.is_new": true,
            "f.out_count_10m": 0, "f.failed_logins_45m": 2},
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ..."
}
```
**Non-money event:** `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`
**Error:** HTTP 400 / 409 / 422 with `{"error":"<CODE>"}`

---

## 3. Architecture

```
                ┌──────────────────────── POST /decide ────────────────────────┐
                │                                                               │
   JSON body ──►│ app.py      parse JSON ──► validate.py (400 codes)           │
                │                 │                                             │
                │                 ▼                                             │
                │        SESSIONS[session_id]  (one isolated night each)        │
                │                 │                                             │
                │                 ▼                                             │
                │ session.py  ┌─ Sequencer ────────────────────────────────┐   │
                │             │ duplicate? → replay stored answer           │   │
                │             │ mismatch?  → 409 PAYLOAD_MISMATCH           │   │
                │             │ too late?  → 409 STALE_SEQ                  │   │
                │             │ early?     → buffer + wait (gap timeout)    │   │
                │             │ next seq   → process, then drain buffer     │   │
                │             └────────────────────┬────────────────────────┘   │
                │                                  ▼                            │
                │             ┌─ Pipeline (§10.2) ──────────────────────────┐   │
                │             │ 1 money in → credit                         │   │
                │             │ 2 frozen?  → DECLINE ACCOUNT_FROZEN         │   │
                │             │ 3 funds?   → DECLINE INSUFFICIENT_FUNDS     │   │
                │             │ 4 rules    → evaluator.py + features.py     │   │
                │             │ 5 capacity → HOLD_CAPACITY_EXCEEDED         │   │
                │             │ 6 freeze   → FREEZE action                  │   │
                │             │ 7 apply money, store response               │   │
                │             └─────────────────────────────────────────────┘   │
                │                                                               │
                │ compiler.py  English rule text ──► compiled JSON rule (cached)│
                │ llm.py       optional Gemini: background cross-check only     │
                └───────────────────────────────────────────────────────────────┘
```

* **One process, one worker, all state in memory.** Every night is a `Session` object, so nights never share state.
* **Per-night serial processing on asyncio.** Many nights run in parallel, but inside one night events are applied strictly one at a time, in `seq` order. That is what keeps balances correct during a rush of 30 simultaneous requests.
* **Python integers** handle every number exactly, including values larger than 32 or 64 bits.

---

## 4. How each requirement is handled

### 4.1 Ordering and out-of-order delivery (Problem Statement §6)
| Situation | What we do |
|---|---|
| `seq` is the next expected one | Process it, then process any buffered successors |
| `seq` arrives early | Buffer it and keep its HTTP request open until its turn |
| A `seq` never arrives | After `config.gap_timeout_ms` (1500 ms) the missing seq is **given up** and the night moves on. The clock restarts whenever progress is made. |
| A given-up seq arrives later | `409 STALE_SEQ` |
| Safety net | No request waits longer than about 7 s, under the 8 s limit |

### 4.2 Idempotency
* **Duplicate:** the same `session_id`, `seq` and payload (`received_at` may differ). It gets the **exact stored response**, even if the rules have changed since, and even when that response was a 422.
* **Same `seq`, different payload:** `409 PAYLOAD_MISMATCH`.
* **Invalid events (400):** they are never stored and don't take their seq's turn, so a later valid copy is processed normally.

### 4.3 Ledger (§10.1, §10.3–10.5)
* Available balance = opening balance + credits − approved debits − open holds.
* `APPROVE` debits the amount. `HOLD` reserves it. `DECLINE` changes nothing. Money coming in is always credited, even into a frozen account.
* An approved **INTERNAL** transfer credits the receiving account immediately. A held one credits it only if the verdict is LEGIT.
* **Analyst verdicts:**
  * FRAUD releases an open hold.
  * LEGIT captures it.
  * Every other case has no money effect: a non-hold, an already-resolved hold, an unknown seq or a future seq.
  * A FRAUD verdict on any transfer marks that payee as a confirmed fraudster for the rest of the night.
* **Hold capacity** is counted per Dhaka clock hour of the held event. A HOLD that is turned into an APPROVE does not use capacity.
* **A freeze** lasts for the rest of the night.

### 4.4 Rule evaluation (Rule Language §1)
* Rules are evaluated by `priority`, with ties broken by `id` in code-point order. Disabled rules are skipped completely. A matching `stop` rule ends evaluation.
* When **several rules match**, the **strictest decision wins**: DECLINE > HOLD > APPROVE.
* `reason_codes` holds the reasons of the matched rules **whose decision is the winning one**, in evaluation order. If no rule matches, the ruleset's `default` is used.
* **Strict typing:**
  * A missing or null fact makes every operator false except `is_missing`. That includes `neq` and `not_in`.
  * Booleans are never numbers.
  * `contains_any` applies Unicode NFC normalisation and lower-cases both sides.

### 4.5 Facts and features (Rule Language §1.5–1.6 and §2)
* Every keyword-table feature is **declared as data** in `features.py`: event types, key, window, whether the current event counts, filter, aggregator (count / sum / max / distinct / latest / minutes-since), and the value when nothing counts.
* Features are computed from the **full history of the night**. A rule added mid-night therefore sees everything that happened before it.
* A window of W minutes means the event's `ts` is in `[t − W, t]`, with both ends included. Minutes are whole minutes, rounded down.
* `facts` holds every built-in fact and feature that an **enabled** rule reads, with `null` when a value is missing. Event fields and anything the table does not define are never echoed.

### 4.6 Validation (§8.4)
| Code | Examples |
|---|---|
| `400 MALFORMED_JSON` | Not JSON, or not a JSON object |
| `400 MISSING_FIELD` | Required field absent or `null` (`memo` is optional; the `first_seen` key is required) |
| `400 INVALID_FIELD` | Non-integer or non-positive amount, bool given as int, unknown rail / entry mode / verdict / segment / age band, malformed timestamp or date |
| `400 UNKNOWN_TYPE` | `type` is not one of the 15 event types |
| `400 UNKNOWN_SESSION` | No `SESSION_START` for this `session_id` |
| `400 UNKNOWN_ACCOUNT` | `account_id`, or the payee of an INTERNAL transfer, is not in `config.accounts` |
| `409 PAYLOAD_MISMATCH` / `STALE_SEQ` | See 4.1 and 4.2 |
| `422 COMPILATION_FAILED` | The ruleset can't be compiled at all. The previous ruleset stays live, and the event still takes its turn. |

A global guard means the API **never returns a 500** or a non-JSON body.

---

## 5. The rule compiler (English → exact rules)

The desk's conventions (Rule Language §1.7) make the language closed: numbers are written in digits, open values are in quotes, boundary and outcome words are fixed, and grouping is explicit. `compiler.py` is therefore a **deterministic parser**. It needs no network and adds no latency, and it gives the same answer every time.

```
"If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee
 they have never paid before, and on top of both of those either the amount is 50000 Taka
 or more or the account has already sent 1 or more outgoing payments (...) in the 10
 minutes before this one, then decline it as an account takeover, freeze the account,
 and don't check any further rules."
                                        │
                                        ▼
{"all":[{"fact":"f.mins_since_sim_swap","op":"lte","value":60},
        {"fact":"counterparty.is_new","op":"eq","value":true},
        {"any":[{"fact":"event.amount","op":"gte","value":50000},
                {"fact":"f.out_count_10m","op":"gte","value":1}]}]}
then DECLINE / ACCOUNT_TAKEOVER / freeze, stop = true
```

1. **Protect the atoms.** Quoted values, parentheses, lists of event kinds ("transfers, MFS cash-outs, card payments or bill payments"), value lists, and phrases like "including this one" or "not counting this one" are protected first.
2. **Extract the outcome.** The decision, reason, freeze and stop are found from their fixed words, whether the outcome is said first or last.
3. **Build the structure.** The condition is split into `all` / `any` / `not` using "both … and", "either … or", "N things:", "any one of these:" and "it is not the case that".
4. **Map each leaf.** Every keyword-table feature is scored on event kinds, aggregation, key (account / customer / card / device / payee), window, whether the current event is included, and filters (failed, ≥10000, ≤100, new payee). The unique best match wins. Built-ins and event fields are matched by their meanings.
5. **Map undefined things to missing.** Something the table doesn't define, such as a risk score or a window the table doesn't have, becomes an `undefined.*` fact that always reads as missing, exactly as the spec requires.

Compiled rules are cached by their text, and a ruleset compiles in a few milliseconds.

**Optional Gemini help (`llm.py`).** When `GEMINI_API_KEY` is set, every new rule text is also compiled by Gemini **in a background thread**. Disagreements with the parser are logged and shown at `/debug/crosscheck`. This never changes an answer and never touches the request path. Gemini is used on the request path only if the parser cannot read a ruleset at all, and then with a 5-second budget. Keys and models are rotated when Gemini returns 429 or 503.

---

## 6. Running locally

```bash
git clone https://github.com/nishan1314/VOID-SYNDICATE-II.git
cd VOID-SYNDICATE-II
pip install -r requirements.txt
uvicorn nightwatch.app:app --host 0.0.0.0 --port 8000 --workers 1
curl http://127.0.0.1:8000/health        # {"status":"ok"}
```
> Always run **one** worker, because state lives in memory.

---

## 7. Testing everything

Start the server first. Every script takes an optional base URL, so the same tests run against the live deployment.

| Command | What it proves |
|---|---|
| `python tests/replay.py Night_Watch_Night_0.json [URL]` | Night 0 is replayed exactly as the grader sends it (the out-of-order wave is concurrent), and every graded field is compared. **Result: 7/7.** |
| `python tests/test_service.py [URL]` | 41 checks: every validation code, duplicates, payload mismatch, holds, hold capacity, insufficient funds, freeze, verdicts, INTERNAL transfers, the gap timeout, the late copy getting STALE_SEQ, and a **30-request rush** on one account |
| `python tests/test_service2.py [URL]` | Mid-night rule replacement over past history, disabled rules, a failed update keeping the old rules, verdict edge cases, 8 parallel nights isolated, and the strictest-decision and reason-code rules |
| `python tests/test_compiler.py`, `tests/test_compiler2.py` | About 60 English phrasings compile to the exact expected rule |
| `python tests/test_features_phrasing.py` | Every keyword-table feature, said in the desk's style, maps to the right keyword |
| `python tests/simulate.py 3000` | A **random-night simulator**: 3,000 nights with shuffled waves, duplicates, drops, rule changes, verdicts and freezes. It checks that no balance goes negative, the ledger reconciles, holds add up, duplicates are idempotent and replay is deterministic. **Result: 0 violations.** |
| `python tests/test_fuzz.py [URL]` | Mutated and garbage requests. Only 200/400/409/422 ever come back, never a 500. |

---

## 8. Deployment

Hosted on **Render** (free web service), using `render.yaml`:

| Setting | Value |
|---|---|
| Runtime | Python |
| Build | `pip install -r requirements.txt` |
| Start | `uvicorn nightwatch.app:app --host 0.0.0.0 --port $PORT --workers 1` |
| Health check | `/health` |

A free Render instance sleeps after 15 idle minutes, so an **external uptime monitor pings `/health` every 5 minutes** for the whole evaluation window. A `Dockerfile` is also included for any container host, including Hugging Face Spaces (port 7860).

---

## 9. Configuration

| Variable | Required | Meaning |
|---|---|---|
| `PORT` | set by host | Port to listen on |
| `GEMINI_API_KEY` | no | One key, or several comma-separated keys, for the background cross-check (`GEMINI_API_KEY_2` also works) |
| `GEMINI_MODEL` | no | Model to try first. The defaults are gemini-3.5-flash, then gemini-3.5-flash-lite, then gemini-flash-lite-latest. |

Without any key the service behaves exactly the same.

---

## 10. Project layout
```
nightwatch/
  app.py         HTTP layer, never-500 guard
  validate.py    request validation (400 codes)
  session.py     per-night sequencer, ledger and decision pipeline
  features.py    keyword-table features and built-in facts
  evaluator.py   strict operator semantics
  compiler.py    deterministic English → rule compiler
  llm.py         optional Gemini fallback and background cross-check
tests/           replay, service, compiler, simulator and fuzz tests
render.yaml      Render blueprint
Dockerfile       container image (port 7860 by default)
```

---

## 11. AI tools used and credits

* **AI coding assistant:** Claude Code (Anthropic, model Claude Opus 5.5) helped design, write and test this code. The team reviewed it and can explain all of it.
* **Runtime AI (optional):** the Google **Gemini API** (gemini-3.5-flash family), used only for the background cross-check and as a last-resort fallback.
* **Open-source libraries:** [FastAPI](https://fastapi.tiangolo.com) (MIT), [Starlette](https://www.starlette.io) (BSD-3), [Uvicorn](https://www.uvicorn.org) (BSD-3), [Pydantic](https://docs.pydantic.dev) (MIT).
* **Problem, rule language and Night 0 data:** RUET CSE Fest 2K27, Byte City AI Hackathon organisers. All data is synthetic.
