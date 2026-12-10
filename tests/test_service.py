"""End-to-end edge tests against a running service (default http://127.0.0.1:8000)."""
import json, sys, threading, time, urllib.request, urllib.error, uuid
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
fails = 0

def post(ev, raw=None):
    data = raw if raw is not None else json.dumps(ev).encode()
    req = urllib.request.Request(BASE + "/decide", data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def expect(name, got, status, **fields):
    global fails
    st, body = got
    bad = [] if st == status else [f"status {st}!={status}"]
    for k, v in fields.items():
        if body.get(k) != v:
            bad.append(f"{k}={body.get(k)!r} want {v!r}")
    if bad:
        fails += 1
        print("FAIL", name, bad, body)
    else:
        print("ok  ", name)

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
        "last_active_days": 1, "avg_monthly_out": 20000, "home_geo": "Dhaka"}
CUST2 = dict(CUST, id="C-2")

def ts(m):
    h, mm = divmod(m, 60)
    return f"2026-12-10T{22 + h:02d}:{mm:02d}:00+06:00"

def night(rules, cap=1, accounts=None):
    sid = "T-" + uuid.uuid4().hex[:8]
    accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                            {"account_id": "A-2", "customer_id": "C-2", "balance": 5000}]
    ev = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
          "config": {"night_start": ts(0), "night_end": ts(100), "hold_capacity_per_hour": cap,
                     "gap_timeout_ms": 1500, "accounts": accounts,
                     "rules": {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": rules}}}
    return sid, post(ev)

def tr(sid, seq, m, amount, cp="X-9", rail="NPSB", acct="A-1", cust=CUST, first_seen=None, memo=None):
    e = {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts(m), "received_at": ts(m),
         "customer": cust, "account_id": acct, "amount": amount, "rail": rail, "device_id": "D-1",
         "geo": "Dhaka", "counterparty": {"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen}}
    if memo is not None:
        e["memo"] = memo
    return e

HOLD_BIG = {"id": "R-H", "priority": 10, "enabled": True,
            "text": "If the amount is 30000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest."}
DECL_FRZ = {"id": "R-D", "priority": 5, "enabled": True,
            "text": "If the amount is 90000 or more, decline it as mule activity, freeze the account, and don't check any further rules."}

# --- validation ---
sid, r = night([HOLD_BIG])
expect("session start", r, 200, decision="ACK")
expect("malformed json", post(None, raw=b"{bad"), 400, error="MALFORMED_JSON")
expect("json array", post(None, raw=b"[1]"), 400, error="MALFORMED_JSON")
e = tr(sid, 2, 1, 100); del e["amount"]
expect("missing amount", post(e), 400, error="MISSING_FIELD")
e = tr(sid, 2, 1, 100); e["amount"] = None
expect("null amount", post(e), 400, error="MISSING_FIELD")
expect("negative amount", post(tr(sid, 2, 1, -5)), 400, error="INVALID_FIELD")
e = tr(sid, 2, 1, 100); e["amount"] = 10.5
expect("float amount", post(e), 400, error="INVALID_FIELD")
expect("bad rail", post(tr(sid, 2, 1, 100, rail="SWIFT")), 400, error="INVALID_FIELD")
e = tr(sid, 2, 1, 100); e["ts"] = "2026-12-10 22:01:00"
expect("bad ts", post(e), 400, error="INVALID_FIELD")
e = tr(sid, 2, 1, 100); e["type"] = "WIRE"
expect("unknown type", post(e), 400, error="UNKNOWN_TYPE")
expect("unknown session", post(tr("NOPE", 2, 1, 100)), 400, error="UNKNOWN_SESSION")
expect("unknown account", post(tr(sid, 2, 1, 100, acct="A-404")), 400, error="UNKNOWN_ACCOUNT")
expect("unknown internal cp", post(tr(sid, 2, 1, 100, rail="INTERNAL", cp="A-404")), 400, error="UNKNOWN_ACCOUNT")
e = tr(sid, 2, 1, 100); del e["counterparty"]["first_seen"]
expect("first_seen key missing", post(e), 400, error="MISSING_FIELD")

# --- ledger + idempotency ---
expect("approve", post(tr(sid, 2, 1, 1000)), 200, decision="APPROVE", balance_after=99000)
expect("duplicate same", post(tr(sid, 2, 1, 1000)), 200, decision="APPROVE", balance_after=99000)
expect("duplicate diff", post(tr(sid, 2, 1, 2000)), 409, error="PAYLOAD_MISMATCH")
expect("hold", post(tr(sid, 3, 2, 40000)), 200, decision="HOLD", balance_after=59000, reason_codes=["ACCOUNT_TAKEOVER"])
expect("capacity exceeded", post(tr(sid, 4, 3, 40000)), 200, decision="APPROVE",
       reason_codes=["HOLD_CAPACITY_EXCEEDED"], matched_rules=["R-H"], balance_after=19000)
expect("insufficient", post(tr(sid, 5, 4, 50000)), 200, decision="DECLINE", reason_codes=["INSUFFICIENT_FUNDS"], balance_after=19000)
v = {"session_id": sid, "seq": 6, "type": "ANALYST_VERDICT", "ts": ts(5), "received_at": ts(5), "ref_seq": 3, "verdict": "FRAUD"}
expect("verdict fraud", post(v), 200, decision="ACK")
expect("released", post(tr(sid, 7, 6, 100)), 200, decision="APPROVE", balance_after=58900)
v2 = dict(v, seq=8, ts=ts(7), received_at=ts(7))
expect("repeat verdict no effect", post(v2), 200, decision="ACK")
cf = {"id": "R-CF", "priority": 1, "enabled": True, "text": "If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity and don't check any further rules."}
ru = {"session_id": sid, "seq": 9, "type": "RULES_UPDATE", "ts": ts(8), "received_at": ts(8),
      "rules": {"version": "T2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [cf, HOLD_BIG]}}
expect("rules update", post(ru), 200, decision="ACK")
r = post(tr(sid, 10, 9, 100))
expect("confirmed fraud payee", r, 200, decision="DECLINE", matched_rules=["R-CF"], reason_codes=["MULE_ACTIVITY"])
print("   facts:", r[1].get("facts"))
expect("dup after rules change", post(tr(sid, 2, 1, 1000)), 200, decision="APPROVE", balance_after=99000)
mi = {"session_id": sid, "seq": 11, "type": "SALARY_CREDIT", "ts": ts(10), "received_at": ts(10), "customer": CUST,
      "account_id": "A-1", "amount": 5000, "source": "ACME"}
expect("salary", post(mi), 200, decision="APPROVE", balance_after=63900, reason_codes=["NONE"])

# --- freeze ---
sid, r = night([DECL_FRZ, HOLD_BIG])
expect("freeze", post(tr(sid, 2, 1, 95000)), 200, decision="DECLINE", actions=[{"type": "FREEZE", "account_id": "A-1"}], balance_after=100000)
expect("frozen", post(tr(sid, 3, 2, 10)), 200, decision="DECLINE", reason_codes=["ACCOUNT_FROZEN"], matched_rules=[])
mi = {"session_id": sid, "seq": 4, "type": "REMITTANCE_IN", "ts": ts(3), "received_at": ts(3), "customer": CUST,
      "account_id": "A-1", "amount": 10, "source_country": "AE"}
expect("credit into frozen", post(mi), 200, decision="APPROVE", balance_after=100010)

# --- internal transfer + LEGIT ---
sid, r = night([HOLD_BIG], cap=5)
expect("internal hold", post(tr(sid, 2, 1, 40000, rail="INTERNAL", cp="A-2")), 200, decision="HOLD", balance_after=60000)
v = {"session_id": sid, "seq": 3, "type": "ANALYST_VERDICT", "ts": ts(2), "received_at": ts(2), "ref_seq": 2, "verdict": "LEGIT"}
expect("legit", post(v), 200, decision="ACK")
expect("receiver credited", post(tr(sid, 4, 3, 100, acct="A-2", cust=CUST2)), 200, decision="APPROVE", balance_after=44900)

# --- out of order + gap timeout + stale ---
sid, r = night([HOLD_BIG], cap=5)
res = {}
def send(k, ev):
    res[k] = post(ev)
th = [threading.Thread(target=send, args=(3, tr(sid, 3, 2, 100))),
      threading.Thread(target=send, args=(2, tr(sid, 2, 1, 200)))]
th[0].start(); time.sleep(0.05); th[1].start()
for t in th: t.join()
expect("ooo seq2", res[2], 200, balance_after=99800)
expect("ooo seq3", res[3], 200, balance_after=99700)
t0 = time.time()
r5 = post(tr(sid, 5, 4, 300))   # seq 4 is lost
dt = time.time() - t0
expect("gap given up", r5, 200, balance_after=99400)
print(f"   waited {dt:.2f}s")
expect("late copy stale", post(tr(sid, 4, 3, 50)), 409, error="STALE_SEQ")

# --- rush: 30 concurrent on one account, arriving in random order ---
import random
sid, r = night([], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}])
evs = [tr(sid, s, s, 1000) for s in range(2, 32)]
random.shuffle(evs)
out = {}
ths = [threading.Thread(target=lambda e=e: out.__setitem__(e["seq"], post(e))) for e in evs]
for t in ths: t.start()
for t in ths: t.join()
appr = sum(1 for s in out if out[s][1].get("decision") == "APPROVE")
expect("rush approvals", (200, {"n": appr}), 200, n=10)
expect("rush last balance", out[31], 200, balance_after=0, reason_codes=["INSUFFICIENT_FUNDS"])
print("FAILURES:", fails)
