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

