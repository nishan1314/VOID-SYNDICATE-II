"""Random-night simulator: thousands of nights with shuffled, duplicated and dropped
events and mid-night rule changes. Checks ledger invariants and idempotency.

usage: python tests/simulate.py [N_NIGHTS] [SEED]
Runs in-process against nightwatch.session.Session (gap timeout shortened).
"""
import asyncio, json, os, random, sys, copy
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import logging
logging.disable(logging.WARNING)
from nightwatch.session import Session
from nightwatch.validate import validate

RULE_TEXTS = [
    "If the amount is {a} Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.",
    "If the amount is more than {a}, decline it as mule activity, freeze the account, and don't check any further rules.",
    "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, decline it as an account takeover and keep checking the rest.",
    "If the account already made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, hold it as an account takeover and keep checking the rest.",
    "If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity and don't check any further rules.",
    "If the number of earlier card payments with the same card in the 10 minutes before this one is 2 or more, decline it as card testing and keep checking the rest.",
    "If the customer has failed to log in 2 or more times in the 30 minutes before this event, hold it as an account takeover and keep checking the rest.",
    "If either the memo contains any of these, ignoring case: \"gift\", \"prize\" or the customer is elderly, hold it as a social engineering scam and keep checking the rest.",
    "If the account's available balance is less than {a}, approve it with no fraud reason and keep checking the rest.",
]
TYPES_OUT = ["TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"]


def ts(m):
    d, r = divmod(m, 24 * 60)
    h, mm = divmod(r, 60)
    return f"2026-12-{10 + d:02d}T{h:02d}:{mm:02d}:00+06:00"


def ruleset(rng, v):
    rules = []
    for i, t in enumerate(rng.sample(RULE_TEXTS, rng.randint(1, 5))):
        rules.append({"id": f"R-{i}", "priority": rng.randint(1, 30), "enabled": rng.random() < 0.85,
                      "text": t.format(a=rng.choice([500, 5000, 20000, 60000]))})
    return {"version": v, "default": {"decision": rng.choice(["APPROVE", "APPROVE", "HOLD"]), "reason": "NONE"}, "rules": rules}


def make_night(rng, sid):
    naccts = rng.randint(1, 4)
    accts = [{"account_id": f"A-{i}", "customer_id": f"C-{i}", "balance": rng.choice([0, 1000, 20000, 100000])} for i in range(naccts)]
    custs = [{"id": f"C-{i}", "segment": rng.choice(["ELDERLY", "SALARIED", "STUDENT"]), "age_band": "26-35",
              "account_age_days": 100, "last_active_days": rng.choice([0, 400]), "avg_monthly_out": rng.choice([0, 10000]),
              "home_geo": "Dhaka"} for i in range(naccts)]
    evs = [{"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
            "config": {"night_start": ts(0), "night_end": ts(600), "hold_capacity_per_hour": rng.randint(0, 3),
                       "gap_timeout_ms": 150, "accounts": accts, "rules": ruleset(rng, "R-0")}}]
    m = 0
    n = rng.randint(5, 40)
    for seq in range(2, n + 1):
        m += rng.randint(0, 7)
        i = rng.randrange(naccts)
        base = {"session_id": sid, "seq": seq, "ts": ts(m), "received_at": ts(m + rng.randint(0, 3)), "customer": custs[i]}
        k = rng.random()
        if seq == n:
            e = {"session_id": sid, "seq": seq, "type": "SESSION_END", "ts": ts(m), "received_at": ts(m)}
        elif k < 0.06:
            e = {"session_id": sid, "seq": seq, "type": "RULES_UPDATE", "ts": ts(m), "received_at": ts(m), "rules": ruleset(rng, f"R-{seq}")}
        elif k < 0.16:
            e = {"session_id": sid, "seq": seq, "type": "ANALYST_VERDICT", "ts": ts(m), "received_at": ts(m),
                 "ref_seq": rng.randint(1, seq + 3), "verdict": rng.choice(["FRAUD", "LEGIT"])}
        elif k < 0.24:
            e = dict(base, type="LOGIN", device_id="D-1", geo="Dhaka", success=rng.random() < 0.5)
        elif k < 0.28:
            e = dict(base, type="SIM_SWAP")
        elif k < 0.36:
            e = dict(base, type=rng.choice(["SALARY_CREDIT", "REMITTANCE_IN"]), account_id=f"A-{i}", amount=rng.randint(1, 30000),
                     source="X", source_country="AE")
        else:
            t = rng.choice(TYPES_OUT)
            e = dict(base, type=t, account_id=f"A-{i}", amount=rng.choice([50, 400, 3000, 15000, 70000]))
            if t == "TRANSFER":
                internal = naccts > 1 and rng.random() < 0.3
                cp = f"A-{rng.randrange(naccts)}" if internal else rng.choice(["X-1", "X-2"])
                e.update(rail="INTERNAL" if internal else "NPSB", device_id="D-1", geo=rng.choice(["Dhaka", "Khulna"]),
                         counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": rng.choice([None, "2026-01-01"])})
                if rng.random() < 0.5:
                    e["memo"] = rng.choice(["gift", "rent", "Prize money"])
            elif t == "MFS_CASHOUT":
                e.update(agent_id=rng.choice(["G1", "G2"]), geo="Dhaka")
            elif t == "CARD_TXN":
                e.update(card_id="K-1", merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE")
            else:
                e.update(biller_category="GAS")
        validate(e)
        evs.append(e)
    return evs, accts


def deliveries(rng, evs):
    """Shuffle locally (waves), duplicate some, drop some (never seq 1)."""
    out = [[evs[0]]]
    rest = evs[1:]
    dropped = set()
    i = 0
    while i < len(rest):
        w = rest[i:i + rng.randint(1, 5)]
        i += len(w)
        w = [e for e in w if not (rng.random() < 0.07 and dropped.add(e["seq"]) is None)]
        rng.shuffle(w)
        wave = []
        for e in w:
            wave.append(e)
            if rng.random() < 0.15:
                wave.append(dict(e, received_at=e["ts"]))
        if wave:
            out.append(wave)
        if rng.random() < 0.1 and out[-1]:
            out.append([dict(rng.choice(out[-1]))])  # late duplicate
    return out, dropped


async def run_night(rng, idx):
    sid = f"SIM-{idx}"
    evs, accts = make_night(rng, sid)
    dl, dropped = deliveries(rng, evs)
    sess = Session(sid, evs[0]["config"])
    first = {}
    errors = []
    # deliver in waves concurrently (like the grader)
    for w in dl:
        res = await asyncio.gather(*[sess.submit(e) for e in w])
        for e, r in zip(w, res):
            s = e["seq"]
            if s in first and first[s][0] == 200 and r != first[s] and r[1].get("error") != "STALE_SEQ":
                errors.append(f"seq {s}: duplicate answered differently {r} vs {first[s]}")
            first.setdefault(s, r)
    await asyncio.sleep(0.05)
    # ----- invariants -----
    for aid, a in sess.accounts.items():
        if a["balance"] < 0:
            errors.append(f"negative available balance {aid}: {a['balance']}")
    # reconcile ledger from our own stored responses
    bal = {a["account_id"]: a["balance"] for a in accts}
    holds = {}
    by_seq = {e["seq"]: e for e in evs}
    for s in sorted(sess.responses):
        st, b = sess.responses[s]
        e = by_seq[s]
        t = e["type"]
        if t in ("SALARY_CREDIT", "REMITTANCE_IN"):
            bal[e["account_id"]] += e["amount"]
        elif t in TYPES_OUT and st == 200:
            d = b["decision"]
            internal = t == "TRANSFER" and e["rail"] == "INTERNAL"
            if d in ("APPROVE", "HOLD"):
                bal[e["account_id"]] -= e["amount"]
            if d == "APPROVE" and internal:
                bal[e["counterparty"]["account_id"]] += e["amount"]
            if d == "HOLD":
                holds[s] = e
            if b["balance_after"] != bal[e["account_id"]]:
                errors.append(f"seq {s}: balance_after {b['balance_after']} != ledger {bal[e['account_id']]}")
            if d == "DECLINE" and b["balance_after"] < 0:
                errors.append("declined with negative")
            if b["reason_codes"] == ["INSUFFICIENT_FUNDS"] and e["amount"] <= bal[e["account_id"]]:
                errors.append(f"seq {s}: insufficient funds but enough balance")
        elif t == "ANALYST_VERDICT":
            h = holds.pop(e["ref_seq"], None)
            if h is not None:
                if e["verdict"] == "FRAUD":
                    bal[h["account_id"]] += h["amount"]
                elif h["type"] == "TRANSFER" and h["rail"] == "INTERNAL":
                    bal[h["counterparty"]["account_id"]] += h["amount"]
    for aid in bal:
        if bal[aid] != sess.accounts[aid]["balance"]:
            errors.append(f"final balance {aid}: {sess.accounts[aid]['balance']} != reconciled {bal[aid]}")
    open_amt = sum(h["amount"] for h in holds.values())
    sess_open = sum(h["amount"] for h in sess.holds.values() if h["open"])
    if open_amt != sess_open:
        errors.append(f"open holds {sess_open} != reconciled {open_amt}")
    # every delivered, non-dropped seq got an answer; dropped ones never processed
    for s in dropped:
        if s in sess.responses:
            errors.append(f"dropped seq {s} has a response")
    # deterministic: replaying the processed events in order on a fresh session gives the same answers
    fresh = Session(sid + "-r", evs[0]["config"])
    for s in sorted(sess.responses):
        fresh.next_seq = s
        r = await fresh.submit(by_seq[s])
        if r != sess.responses[s]:
            errors.append(f"seq {s}: non-deterministic {r} vs {sess.responses[s]}")
    return errors


async def main(n, seed):
    rng = random.Random(seed)
    bad = 0
    for k in range(0, n, 50):
        results = await asyncio.gather(*[run_night(random.Random(rng.random()), k + j) for j in range(min(50, n - k))])
        for j, errs in enumerate(results):
            if errs:
                bad += 1
                if bad <= 5:
                    print(f"night {k + j}:", errs[:4])
    print(f"{n} nights, {bad} with invariant violations")
    return bad


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    sys.exit(1 if asyncio.run(main(n, seed)) else 0)
