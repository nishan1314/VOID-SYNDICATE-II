import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nightwatch.compiler import compile_text
L = lambda f, o, v=None: {"fact": f, "op": o, "value": v}
C = [
 ("Decline it as mule activity when both the number of different accounts that sent transfers to the same payee account in the 60 minutes before this one, not counting this one, is 4 or more and it is not the case that the payee's bank is \"Byte City Bank\". Don't check any further rules.",
  {"all": [L("f.payers_60m","gte",4), {"not": L("event.counterparty.bank","eq","Byte City Bank")}]}),
 ("If the number of different accounts that sent transfers to the same payee account in the 60 minutes before this one, including this one, is 5 or more, hold it as mule activity and keep checking the rest.",
  L("f.senders_to_cp_60m","gte",5)),
 ("If the number of different accounts that sent transfers to the same payee account in the 30 minutes before this one, including this one, is 2 or more, hold it as mule activity and keep checking the rest.",
  L("f.cp_senders_30m","gte",2)),
 ("If the customer logged in successfully 5 minutes ago or less, approve it with no fraud reason and keep checking the rest.", L("f.mins_since_login","lte",5)),
 ("If the customer's latest failed login was 10 minutes ago or less, hold it as an account takeover and keep checking the rest.", L("f.mins_since_fail","lte",10)),
 ("If the number of different devices the customer logged in from in the 60 minutes before this one is 3 or more, hold it as an account takeover and keep checking the rest.", L("f.devices_60m","gte",3)),
 ("If the number of different customers who logged in or made transfers on the same device in the 60 minutes before this one is 2 or more, hold it as mule activity and keep checking the rest.", L("f.dev_people_60m","gte",2)),
 ("If the customer made 2 or more MFS cash-outs in the 60 minutes before this one, hold it as mule activity and keep checking the rest.", L("f.cash_count_60m","gte",2)),
 ("If the account made 2 or more MFS cash-outs in the 10 minutes before this one, hold it as mule activity and keep checking the rest.", L("f.cashouts_10m","gte",2)),
 ("If the sum of the amounts of the customer's earlier transfers or logins in the 60 minutes before this one is more than 50000, hold it as an account takeover and keep checking the rest.", L("f.cust_amt_60m","gt",50000)),
 ("If the sum of the earlier transfers from the same account to payees the customer had never paid before, in the 90 minutes before this one, is 40000 or more, hold it as a social engineering scam and keep checking the rest.", L("f.out_new_sum_90m","gte",40000)),
 ("If the customer first paid this payee 2 days ago or less, hold it as a social engineering scam and keep checking the rest.", L("counterparty.first_seen_days","lte",2)),
 ("If the method of the customer's latest earlier password reset is \"CALL_CENTER\", hold it as an account takeover and keep checking the rest.", L("f.last_reset_method","eq","CALL_CENTER")),
 ("If the transfer is sent from a device other than the new device of the customer's latest device change ... ", None),
 ("If the largest amount among card payments with the same card in the 120 minutes before this one, including this one, is 5000 or more, decline it as card testing and keep checking the rest.", L("f.card_max_120m","gte",5000)),
 ("If the largest earlier MFS cash-out from the same account in the 45 minutes before this one is at least 9000, hold it as mule activity and keep checking the rest.", L("f.cash_max_45m","gte",9000)),
 ("If the account's latest outgoing payment (a transfer, MFS cash-out, card payment or bill payment) was 2 minutes ago or less, hold it as an account takeover and keep checking the rest.", L("f.mins_since_out","lte",2)),
 ("If the account made 5 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 60 minutes before this one, hold it as an account takeover and keep checking the rest.", L("f.out_cnt_60m","gte",5)),
 ("If the customer failed to log in 2 or more times in the 25 minutes before this event, hold it as an account takeover and keep checking the rest.", L("f.failed_25m","gte",2)),
 ("If the customer is aged 60 or more and the rail is one of \"NPSB\" or \"RTGS\", hold it as a social engineering scam and keep checking the rest.", {"all":[L("event.customer.age_band","eq","60+"), L("event.rail","in",["NPSB","RTGS"])]}),
 ("If the transfer is made in \"Dhaka\" and the customer's usual city is \"Rajshahi\", hold it as an account takeover and keep checking the rest.", {"all":[L("event.geo","eq","Dhaka"), L("event.customer.home_geo","eq","Rajshahi")]}),
 ("Hold it as card testing and keep checking the rest if any one of these three things holds: the number of earlier card payments with the same card in the 5 minutes before this one is 2 or more, the number of earlier card payments with the same card in the 15 minutes before this one is 4 or more, or the largest amount among earlier card payments with the same card in the 30 minutes before this one is less than 50.",
  {"any":[L("f.card_cnt_5m","gte",2), L("f.card_txn_15m","gte",4), L("f.card_max_30m","lt",50)]}),
 ("If the memo of the latest earlier transfer or MFS cash-out from the same account is missing or null, approve it with no fraud reason and keep checking the rest.", L("f.last_out_memo","is_missing")),
 ("If the account has been open for 30 days or less, hold it as mule activity and keep checking the rest.", L("event.customer.account_age_days","lte",30)),
 ("If the merchant's category is one of \"GIFT_CARDS\" or \"CRYPTO\", decline it as card testing and keep checking the rest.", L("event.merchant.category","in",["GIFT_CARDS","CRYPTO"])),
 ("If the bill category is \"ELECTRICITY\", approve it with no fraud reason and keep checking the rest.", L("event.biller_category","eq","ELECTRICITY")),
 ("If the MFS agent is \"AG-7\", hold it as mule activity and keep checking the rest.", L("event.agent_id","eq","AG-7")),
 ("If the sum of the outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 15 minutes before this one is at least 1, hold it and keep checking the rest as an account takeover.", L("f.out_sum_15m","gte",1)),
 ("If it's an MFS cash-out and the amount is 20000 or more, hold it as mule activity and keep checking the rest.", {"all":[L("event.type","eq","MFS_CASHOUT"), L("event.amount","gte",20000)]}),
 ("If the customer's segment is something other than \"STUDENT\", approve it with no fraud reason and keep checking the rest.", L("event.customer.segment","neq","STUDENT")),
 ("If the payment is made from the customer's home city equals false, hold it as an account takeover and keep checking the rest.", L("txn.geo_is_home","eq",False)),
]
fail=0
for t,w in C:
    if w is None: continue
    try:
        g=compile_text(t)
    except Exception as e:
        fail+=1; print("ERROR",t[:80],e); continue
    if g["when"]!=w:
        fail+=1; print("FAIL",t[:100]); print("  got ",json.dumps(g["when"])); print("  want",json.dumps(w))
print("failures",fail)
