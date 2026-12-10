"""Mid-night rule replacement over past history, parallel nights, verdict edge cases."""
import os, sys, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import svc_lib as S
from svc_lib import post, expect, night, tr, ts, CUST

# features must see events from before the RULES_UPDATE whose rule first reads them
sid, r = night([])
login = {"session_id": sid, "seq": 2, "type": "LOGIN", "ts": ts(1), "received_at": ts(1), "customer": CUST,
         "device_id": "D-1", "geo": "Dhaka", "success": False}
post(login)
post(dict(login, seq=3, ts=ts(2), received_at=ts(2)))
post(tr(sid, 4, 3, 100))
post(tr(sid, 5, 4, 100, cp="X-1"))
rule = {"id": "R-F", "priority": 1, "enabled": True,
        "text": "If the customer has failed to log in 2 or more times in the 20 minutes before this event, and the account already made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, hold it as an account takeover and keep checking the rest."}
off = {"id": "R-OFF", "priority": 0, "enabled": False,
       "text": "If the account's available balance is 1 or more, decline it as mule activity and don't check any further rules."}
ru = {"session_id": sid, "seq": 6, "type": "RULES_UPDATE", "ts": ts(5), "received_at": ts(5),
      "rules": {"version": "X", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [off, rule]}}
expect("update", post(ru), 200, decision="ACK")
r = post(tr(sid, 7, 6, 100))
expect("history features after update", r, 200, decision="HOLD", matched_rules=["R-F"],
       facts={"f.failed_logins_20m": 2, "f.out_count_10m": 2})
# failed compile keeps previous ruleset
bad = {"session_id": sid, "seq": 8, "type": "RULES_UPDATE", "ts": ts(7), "received_at": ts(7),
       "rules": {"version": "Y", "default": {"decision": "APPROVE", "reason": "NONE"},
                 "rules": [{"id": "Z", "priority": 1, "enabled": True, "text": "gibberish without an outcome"}]}}
st, b = post(bad)
print("   bad ruleset ->", st, b)
st2, b2 = post(bad)
expect("dup of 422 replays", (st2, b2), st, **b)
r = post(tr(sid, 9, 8, 100))
expect("previous rules still live", r, 200, matched_rules=["R-F"])

# verdict edge cases
sid, r = night([S.HOLD_BIG] if hasattr(S, "HOLD_BIG") else [{"id": "R-H", "priority": 10, "enabled": True,
         "text": "If the amount is 30000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest."}], cap=5)
v = lambda seq, ref, verdict, m: {"session_id": sid, "seq": seq, "type": "ANALYST_VERDICT", "ts": ts(m), "received_at": ts(m), "ref_seq": ref, "verdict": verdict}
expect("verdict on future seq", post(v(2, 50, "FRAUD", 1)), 200, decision="ACK")
expect("approve small", post(tr(sid, 3, 2, 100)), 200, decision="APPROVE", balance_after=99900)
expect("verdict on non-hold", post(v(4, 3, "LEGIT", 3)), 200, decision="ACK")
expect("balance unchanged", post(tr(sid, 5, 4, 100, cp="X-2")), 200, balance_after=99800)
expect("fraud verdict on approved transfer", post(v(6, 3, "FRAUD", 5)), 200, decision="ACK")
cf = {"id": "R-CF", "priority": 1, "enabled": True, "text": "If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity and don't check any further rules."}
post({"session_id": sid, "seq": 7, "type": "RULES_UPDATE", "ts": ts(6), "received_at": ts(6),
      "rules": {"version": "Z", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [cf]}})
expect("payee X-9 now fraud", post(tr(sid, 8, 7, 100)), 200, decision="DECLINE", facts={"counterparty.confirmed_fraud": True})
expect("other payee fine", post(tr(sid, 9, 8, 100, cp="X-2")), 200, decision="APPROVE", facts={"counterparty.confirmed_fraud": False})
expect("non-transfer has no confirmed_fraud", post({"session_id": sid, "seq": 10, "type": "BILL_PAY", "ts": ts(9), "received_at": ts(9),
       "customer": CUST, "account_id": "A-1", "amount": 10, "biller_category": "GAS"}), 200, decision="APPROVE", facts={"counterparty.confirmed_fraud": None})

# parallel nights are isolated
res = {}
def run(k):
    sid, _ = night([], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}])
    res[k] = [post(tr(sid, s, s, 300))[1]["balance_after"] for s in range(2, 6)]
th = [threading.Thread(target=run, args=(k,)) for k in range(8)]
[t.start() for t in th]; [t.join() for t in th]
expect("isolation", (200, {"ok": all(v == [700, 400, 100, 100] for v in res.values())}), 200, ok=True)
print("FAILURES:", S.fails)

# official clarification: strictest decision wins; reasons only from rules with that decision
S.fails = 0
R1 = {"id": "R-A", "priority": 1, "enabled": True, "text": "If the amount is 10 or more, hold it as an account takeover and keep checking the rest."}
R2 = {"id": "R-B", "priority": 2, "enabled": True, "text": "If the amount is 10 or more, decline it as mule activity and keep checking the rest."}
R3 = {"id": "R-C", "priority": 3, "enabled": True, "text": "If the amount is 10 or more, decline it as card testing and keep checking the rest."}
R4 = {"id": "R-D", "priority": 4, "enabled": True, "text": "If the amount is 10 or more, approve it with no fraud reason and keep checking the rest."}
sid, _ = night([R4, R3, R2, R1], cap=5)
expect("strictest wins, reasons of winners only", post(tr(sid, 2, 1, 100)), 200, decision="DECLINE",
       matched_rules=["R-A", "R-B", "R-C", "R-D"], reason_codes=["MULE_ACTIVITY", "CARD_TESTING"])
sid, _ = night([R4, R1], cap=5)
expect("hold beats approve", post(tr(sid, 2, 1, 100)), 200, decision="HOLD", reason_codes=["ACCOUNT_TAKEOVER"])
# duplicate with different received_at is still a duplicate
e = tr(sid, 3, 2, 100)
first = post(e)
e2 = dict(e, received_at=ts(9))
expect("dup differing only in received_at", post(e2), first[0], **first[1])
e3 = dict(e, amount=101)
expect("real mismatch", post(e3), 409, error="PAYLOAD_MISMATCH")
print("FAILURES (clarification):", S.fails)
