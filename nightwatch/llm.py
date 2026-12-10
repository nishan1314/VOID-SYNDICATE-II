"""Optional Gemini fallback for rule texts the deterministic parser cannot read.

Only used when GEMINI_API_KEY is set. The answer is validated against the
keyword table; any fact the table does not define becomes "undefined.*",
which always reads as missing.
"""
import json
import logging
import os
import re
import urllib.request

from .features import FEATURES, BUILTINS

log = logging.getLogger("nightwatch.llm")
MODELS = [m for m in [os.environ.get("GEMINI_MODEL"), "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"] if m]
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}
EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo", "event.device_id",
    "event.rail", "event.memo", "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq", "event.verdict",
}

PROMPT = """You compile one bank fraud rule, spoken in English, into exact JSON.
Return ONLY JSON: {"when": condition, "then": {"decision": "APPROVE|HOLD|DECLINE", "reason": "ACCOUNT_TAKEOVER|MULE_ACTIVITY|SOCIAL_ENGINEERING_SCAM|CARD_TESTING|DORMANT_REACTIVATION|NONE", "freeze": bool}, "stop": bool}
condition = {"fact": keyword, "op": op, "value": v} | {"all": [..]} | {"any": [..]} | {"not": condition}
ops: eq neq gt gte lt lte in not_in contains_any is_missing.
Wording: "X or more"/"at least X" = gte; "X or less"/"no more than X" = lte; "more than X" = gt; "less than X" = lt;
"is not equal to"/"is something other than" = neq; "is one of" = in; "is none of" = not_in;
"contains any of these, ignoring case" = contains_any; "is missing or null" = is_missing; "it is not the case that" = not.
"and freeze the account" = freeze true; "don't check any further rules" = stop true; "keep checking the rest" = stop false.
Quoted values are strings exactly as quoted. "the number 1" is the integer 1; "the string \\"7000\\"" is a string.
If the text names something not in this keyword list (or a feature with a window the list does not have), use the fact "undefined.thing".
Never add conditions. Allowed facts: %s
Feature meanings: %s
Example: "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before ... then decline it as an account takeover, freeze the account, and don't check any further rules." -> facts f.mins_since_sim_swap lte 60, counterparty.is_new eq true.
Rule text: %s"""


def _desc():
    out = []
    for n, s in FEATURES.items():
        out.append(f"{n}: {s['agg']} of {sorted(s['types'])} same {s['key']}"
                   + (f" field {s['field']}" if s['field'] else "")
                   + (f" filter {s['flt'].__name__}" if s['flt'] else "")
                   + (f" window {s['window']}m" if s['window'] else "")
                   + (" incl current" if s['inc'] else " excl current"))
    return "; ".join(out)


def _clean(c, depth=0):
    if depth > 8 or not isinstance(c, dict):
        raise ValueError("bad cond")
    for k in ("all", "any"):
        if k in c:
            return {k: [_clean(x, depth + 1) for x in c[k]]}
    if "not" in c:
        return {"not": _clean(c["not"], depth + 1)}
    f, op = c.get("fact"), c.get("op")
    if op not in OPS or not isinstance(f, str):
        raise ValueError("bad leaf")
    if f not in FEATURES and f not in BUILTINS and f not in EVENT_FIELDS:
        f = "undefined." + re.sub(r"\W+", "_", f)
    return {"fact": f, "op": op, "value": c.get("value")}


import time as _time
DEADLINE = [0.0]  # request-path budget, set per ruleset by the compiler


def _keys():
    """GEMINI_API_KEY may hold several comma-separated keys; GEMINI_API_KEY_2.. are also read."""
    ks = [k.strip() for k in os.environ.get("GEMINI_API_KEY", "").split(",") if k.strip()]
    for i in range(2, 6):
        k = os.environ.get(f"GEMINI_API_KEY_{i}", "").strip()
        if k:
            ks.append(k)
    return ks


def compile_with_llm(text, timeout=None):
    keys = _keys()
    if not keys:
        return None
    if timeout is None:
        timeout = DEADLINE[0] - _time.time()
        if timeout < 0.5:
            log.warning("no time budget left for gemini fallback")
            return None
        timeout = min(timeout, 4.0)
    allowed = ", ".join(sorted(FEATURES) + sorted(BUILTINS) + sorted(EVENT_FIELDS))
    prompt = PROMPT % (allowed, _desc(), text)
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}).encode()
    t_end = _time.time() + timeout
    j = None
    attempts = [(m, k) for m in MODELS for k in keys]  # rotate keys on 429/503, then models
    for model, key in attempts:
        left = t_end - _time.time()
        if left < 0.3:
            break
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                              "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=left) as r:
                data = json.loads(r.read())
            parts = data["candidates"][0]["content"]["parts"]
            out = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            out = re.sub(r"^```(?:json)?|```$", "", out.strip()).strip()
            j = json.loads(out)
            break
        except Exception as e:  # 404 retired model, 503 overload, bad JSON: try the next model
            log.warning("gemini %s (key #%d) failed: %s", model, keys.index(key) + 1, e)
    if j is None:
        return None
    try:
        then = j["then"]
        if then["decision"] not in DECISIONS or then["reason"] not in REASONS:
            return None
        return {"when": _clean(j["when"]),
                "then": {"decision": then["decision"], "reason": then["reason"],
                         "freeze": bool(then.get("freeze")) and then["decision"] == "DECLINE"},
                "stop": bool(j.get("stop"))}
    except Exception as e:  # network, quota, bad JSON
        log.warning("gemini fallback failed: %s", e)
        return None


# ---------------------------------------------------------------------------
# Background cross-check: Gemini compiles each new rule text off the request
# path; disagreements with the deterministic parser are logged and kept for
# GET /debug/crosscheck. It never changes an answer.
# ---------------------------------------------------------------------------
import threading
import queue

CROSSCHECK = {"checked": 0, "agree": 0, "disagree": [], "failed": 0}
_seen = set()
_q = queue.Queue()


def _norm(c):
    if "all" in c:
        return {"all": sorted((_norm(k) for k in c["all"]), key=json.dumps)}
    if "any" in c:
        return {"any": sorted((_norm(k) for k in c["any"]), key=json.dumps)}
    if "not" in c:
        return {"not": _norm(c["not"])}
    f = c["fact"]
    return {"fact": "undefined" if f.startswith("undefined.") else f, "op": c["op"], "value": c.get("value")}


def _worker():
    while True:
        rid, text, parsed = _q.get()
        try:
            got = compile_with_llm(text, timeout=30)
            CROSSCHECK["checked"] += 1
            if got is None:
                CROSSCHECK["failed"] += 1
                continue
            a = {"when": _norm(parsed["when"]), "then": parsed["then"], "stop": parsed["stop"]}
            b = {"when": _norm(got["when"]), "then": got["then"], "stop": got["stop"]}
            if a == b:
                CROSSCHECK["agree"] += 1
            else:
                rec = {"rule": rid, "text": text, "parser": a, "gemini": b}
                CROSSCHECK["disagree"].append(rec)
                del CROSSCHECK["disagree"][:-200]
                log.warning("CROSSCHECK DISAGREE %s", json.dumps(rec, ensure_ascii=False))
        except Exception as e:
            CROSSCHECK["failed"] += 1
            log.warning("crosscheck error: %s", e)


_started = False


def crosscheck(rule_id, text, parsed):
    """Queue a background comparison. No-op without a key; never blocks."""
    global _started
    if not _keys() or text in _seen:
        return
    _seen.add(text)
    if not _started:
        _started = True
        threading.Thread(target=_worker, daemon=True).start()
    _q.put((rule_id, text, parsed))
