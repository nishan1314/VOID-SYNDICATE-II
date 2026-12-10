"""Paraphrase tests for the deterministic compiler (texts written per Rule Language 1.7)."""
import json
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nightwatch.compiler import compile_text, CompileError

L = lambda f, o, v=None: {"fact": f, "op": o, "value": v}
CASES = [
    ("Hold it for the analysts as mule activity when the number of different accounts that sent transfers to the same payee account in the 15 minutes before this one, including this one, is 3 or more, and keep checking the rest.",
     L("f.senders_15m", "gte", 3), "HOLD", "MULE_ACTIVITY", False, False),
    ("If the number of earlier card payments with the same card in the 10 minutes before this one is at least 4, decline it as card testing and don't check any further rules.",
     L("f.card_count_10m", "gte", 4), "DECLINE", "CARD_TESTING", False, True),
    ("If the customer's segment is elderly and the memo contains any of these, ignoring case: \"lottery\", \"prize\" or \"পুরস্কার\", hold it as a social engineering scam, and keep checking the rest.",
     {"all": [L("event.customer.segment", "eq", "ELDERLY"), L("event.memo", "contains_any", ["lottery", "prize", "পুরস্কার"])]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("Approve it with no fraud reason if the transfer is sent by RTGS, and don't check any further rules.",
     L("event.rail", "eq", "RTGS"), "APPROVE", "NONE", False, True),
    ("Decline it as a dormant reactivation and freeze the account when both the customer was last active 180 days ago or more... ",
     None, None, None, None, None),
    ("If the customer was last active 180 or more days before tonight and the amount is more than 20000 Taka, decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
     {"all": [L("event.customer.last_active_days", "gte", 180), L("event.amount", "gt", 20000)]}, "DECLINE", "DORMANT_REACTIVATION", True, True),
    ("If it is not the case that the payment is made from the customer's home city, and the amount is at least 30000 Taka, hold it as an account takeover and keep checking the rest.",
     {"all": [{"not": L("txn.geo_is_home", "eq", True)}, L("event.amount", "gte", 30000)]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the customer has failed to log in 3 or more times in the 50 minutes before this event, hold it as an account takeover, and keep checking the rest.",
     "UNDEF", "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the merchant's country is none of these: \"BD\", and the card is used online, decline it as card testing and keep checking the rest.",
     {"all": [L("event.merchant.country", "not_in", ["BD"]), L("event.entry_mode", "eq", "ONLINE")]}, "DECLINE", "CARD_TESTING", False, False),
    ("If the customer's age band is 60+ and the amount is 10000 Taka or more, hold it as a social engineering scam and keep checking the rest.",
     {"all": [L("event.customer.age_band", "eq", "60+"), L("event.amount", "gte", 10000)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If either the sum of the outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 60 minutes before this one is 100000 Taka or more, or the amount is at least 200 percent of the customer's average monthly outgoing amount, hold it as an account takeover and keep checking the rest.",
     {"any": [L("f.out_sum_60m", "gte", 100000), L("txn.amount_pct_of_monthly_avg", "gte", 200)]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("When any one of these is true: the payee has been confirmed as a fraudster by the analysts; the number of different MFS agents who paid out cash-outs from the same account in the 90 minutes before this one, including this one, is 3 or more; or the memo is missing or null, decline it as mule activity, freeze the account, and don't check any further rules.",
     {"any": [L("counterparty.confirmed_fraud", "eq", True), L("f.agents_90m", "gte", 3), L("event.memo", "is_missing")]}, "DECLINE", "MULE_ACTIVITY", True, True),
    ("If whether the payee is new equals the number 1, decline it as an account takeover and don't check any further rules.",
     L("counterparty.is_new", "eq", 1), "DECLINE", "ACCOUNT_TAKEOVER", False, True),
    ("If the customer's password was reset 30 minutes ago or less and the customer's latest device change was 30 minutes ago or less, hold it for the analysts as an account takeover and keep checking the rest.",
     {"all": [L("f.mins_since_reset", "lte", 30), L("f.mins_since_device_change", "lte", 30)]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the customer's risk score is 80 or more, decline it as an account takeover and don't check any further rules.",
     "UNDEF", "DECLINE", "ACCOUNT_TAKEOVER", False, True),
    ("If the payee's name is \"Rakib Traders\" and the transfer goes to a payee the customer has never paid before, hold it as a social engineering scam and keep checking the rest.",
     {"all": [L("event.counterparty.name", "eq", "Rakib Traders"), L("counterparty.is_new", "eq", True)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the number of bill payments from the same account in the 20 minutes before this one is more than 2, hold it as an account takeover and keep checking the rest.",
     L("f.bills_20m", "gt", 2), "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the hour on a clock in Dhaka is less than 5, and the account balance is no more than 1000, hold it as an account takeover and keep checking the rest.",
     {"all": [L("txn.hour", "lt", 5), L("account.balance", "lte", 1000)]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and keep checking the rest.",
     {"all": []}, "APPROVE", "NONE", False, False),
    ("If the rail is one of an empty list of values, which is never true, decline it as mule activity and keep checking the rest.",
     L("event.rail", "in", []), "DECLINE", "MULE_ACTIVITY", False, False),
    ("If the number of failed logins from the same device in the 30 minutes before this one is 3 or more, decline it as an account takeover and don't check any further rules.",
     L("f.dev_fail_30m", "gte", 3), "DECLINE", "ACCOUNT_TAKEOVER", False, True),
    ("If the largest amount among the earlier transfers from the same account in the 60 minutes before this one is less than 5000, and the amount is 50000 or more, hold it as an account takeover and keep checking the rest.",
     {"all": [L("f.tr_max_60m", "lt", 5000), L("event.amount", "gte", 50000)]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the number of earlier card payments of 100 Taka or less with the same card in the 10 minutes before this one is 3 or more, decline it as card testing, freeze the account, and don't check any further rules.",
     L("f.small_card_10m", "gte", 3), "DECLINE", "CARD_TESTING", True, True),
    ("If the number of earlier transfers or MFS cash-outs of at least 10000 Taka from the same device in the 60 minutes before this one is 2 or more, hold it as mule activity and keep checking the rest.",
     L("f.dev_big_60m", "gte", 2), "HOLD", "MULE_ACTIVITY", False, False),
    ("If the customer added this payee as a beneficiary 15 minutes ago or less, and the amount is at least 20000, hold it as a social engineering scam and keep checking the rest.",
     {"all": [L("counterparty.mins_since_beneficiary_add", "lte", 15), L("event.amount", "gte", 20000)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the memo of the latest earlier transfer from the same account contains any of these, ignoring case: \"gift\", hold it as a social engineering scam and keep checking the rest.",
     L("f.last_memo", "contains_any", ["gift"]), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the amount is not equal to the string \"7000\", approve it with no fraud reason and keep checking the rest.",
     L("event.amount", "neq", "7000"), "APPROVE", "NONE", False, False),
    ("If the sum of the outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this one, including this one, is 60000 or more, hold it as an account takeover and keep checking the rest.",
     L("f.out_sum_30m_inc", "gte", 60000), "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If both the customer is elderly and either the transfer is sent over NPSB or the payee is new to this customer, hold it as a social engineering scam and keep checking the rest.",
     None, None, None, None, None),
]

fail = 0
for text, when, dec, reason, freeze, stop in CASES:
    if when is None:
        continue
    try:
        got = compile_text(text)
    except CompileError as e:
        print("ERROR", text[:70], e)
        fail += 1
        continue
    w = got["when"]
    ok_when = (w.get("fact", "").startswith("undefined.") if when == "UNDEF" else w == when)
    ok = ok_when and got["then"] == {"decision": dec, "reason": reason, "freeze": freeze} and got["stop"] == stop
    if not ok:
        fail += 1
        print("FAIL", text[:90])
        print("   got ", json.dumps(got))
        print("   want", json.dumps({"when": when, "then": [dec, reason, freeze], "stop": stop}))
print("compiler failures:", fail)
