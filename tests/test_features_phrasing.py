"""Every keyword-table feature, said in several desk-style ways, must compile to that keyword."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nightwatch.compiler import compile_text

OUT4 = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"
OUT4b = "outgoing payment (a transfer, MFS cash-out, card payment or bill payment)"
P = {
 "f.agents_90m": ["the number of different MFS agents among the MFS cash-outs of the same account in the 90 minutes before this event, including this one, is 3 or more",
                  "the account's MFS cash-outs in the 90 minutes before this one, this one included, were paid out by 3 or more different agents"],
 "f.bills_20m": ["the number of earlier bill payments from the same account in the 20 minutes before this one is 3 or more",
                 "the account made 3 or more bill payments in the 20 minutes before this one"],
 "f.card_30m": ["the number of earlier card payments with the same card in the 30 minutes before this one is 3 or more"],
 "f.card_cnt_5m": ["the same card was used for 3 or more earlier card payments in the 5 minutes before this one"],
 "f.card_count_10m": ["the number of earlier card payments on this card in the 10 minutes before this one is 3 or more"],
 "f.card_max_120m": ["the largest amount among the card payments of the same card in the 120 minutes before this one, including this one, is 3 or more"],
 "f.card_max_30m": ["the largest amount among the earlier card payments of the same card in the 30 minutes before this one is 3 or more"],
 "f.card_txn_15m": ["the number of earlier card payments with the same card in the 15 minutes before this one is 3 or more"],
 "f.cash_count_60m": ["the number of earlier MFS cash-outs by the same customer in the 60 minutes before this one is 3 or more",
                      "the customer made 3 or more MFS cash-outs in the 60 minutes before this one"],
 "f.cash_max_45m": ["the largest amount among the earlier MFS cash-outs from the same account in the 45 minutes before this one is 3 or more"],
 "f.cashouts_10m": ["the number of earlier MFS cash-outs from the same account in the 10 minutes before this one is 3 or more"],
 "f.cp_senders_30m": ["the number of different accounts that sent transfers to the same payee account in the 30 minutes before this one, including this one, is 3 or more"],
 "f.cust_amt_60m": ["the total amount of the customer's earlier transfers or logins in the 60 minutes before this one is 3 or more"],
 "f.dev_big_60m": ["the number of earlier transfers or MFS cash-outs of 10000 Taka or more from the same device in the 60 minutes before this one is 3 or more"],
 "f.dev_fail_30m": ["the number of earlier failed logins on the same device in the 30 minutes before this one is 3 or more"],
 "f.dev_people_60m": ["the number of different customers among the earlier logins or transfers from the same device in the 60 minutes before this one is 3 or more"],
 "f.devices_60m": ["the number of different devices among the customer's earlier logins in the 60 minutes before this one is 3 or more"],
 "f.failed_25m": ["the customer failed to log in 3 or more times in the 25 minutes before this one"],
 "f.failed_logins_20m": ["the number of the customer's earlier failed logins in the 20 minutes before this event is 3 or more"],
 "f.failed_logins_60m": ["the customer has failed to log in 3 or more times in the 60 minutes before this event"],
 "f.last_memo": ["the memo of the latest earlier transfer from the same account is \"x\""],
 "f.last_out_memo": ["the memo of the latest earlier transfer or MFS cash-out from the same account is \"x\""],
 "f.last_reset_method": ["the method of the customer's latest earlier password reset is \"x\"",
                         "the customer's most recent password reset was done by the method \"x\""],
 "f.mins_since_device_change": ["the customer's latest device change was 3 minutes ago or less",
                                "3 or fewer minutes have passed since the customer's latest device change"],
 "f.mins_since_fail": ["the customer's latest failed login was 3 minutes ago or less"],
 "f.mins_since_login": ["the customer's latest successful login was 3 minutes ago or less"],
 "f.mins_since_out": [f"the account's latest earlier {OUT4b} was 3 minutes ago or less"],
 "f.mins_since_reset": ["the customer's password was reset 3 minutes ago or less"],
 "f.mins_since_sim_swap": ["the customer's latest SIM swap was 3 minutes ago or less"],
 "f.new_device": ["the new device of the customer's latest device change is \"x\""],
 "f.out_cnt_60m": [f"the number of earlier {OUT4} from the same account in the 60 minutes before this one is 3 or more"],
 "f.out_count_15m": [f"the account already made 3 or more {OUT4} in the 15 minutes before this one"],
 "f.out_new_sum_90m": ["the sum of the amounts of the earlier transfers from the same account to payees the customer has never paid before, in the 90 minutes before this one, is 3 or more"],
 "f.out_sum_30m_inc": [f"the sum of the {OUT4} from the same account in the 30 minutes before this one, including this one, is 3 or more"],
 "f.out_sum_90m": [f"the total amount of the earlier {OUT4} from the same account in the 90 minutes before this one is 3 or more"],
 "f.out_sum_30m": [f"the sum of the earlier {OUT4} from the same account in the 30 minutes before this one, not counting this one, is 3 or more"],
 "f.payers_60m": ["the number of different accounts that sent earlier transfers to the same payee account in the 60 minutes before this one is 3 or more"],
 "f.senders_15m": ["the number of different sending accounts among the transfers to the same payee account in the 15 minutes before this one, this one included, is 3 or more"],
 "f.senders_to_cp_60m": ["the number of different accounts that sent transfers to the same payee account in the 60 minutes before this one, including this one, is 3 or more"],
 "f.small_card_10m": ["the number of earlier card payments of no more than 100 Taka with the same card in the 10 minutes before this one is 3 or more"],
 "f.tr_max_60m": ["the largest amount among the earlier transfers from the same account in the 60 minutes before this one is 3 or more"],
 "account.balance": ["the account's available balance just before this payment is 3 or more"],
 "counterparty.mins_since_beneficiary_add": ["the customer added this payee as a beneficiary 3 minutes ago or less"],
 "counterparty.first_seen_days": ["the customer first paid this payee 3 days ago or less"],
}
fail = 0
for fact, phr in P.items():
    for p in phr:
        t = f"If {p}, hold it as an account takeover and keep checking the rest."
        try:
            w = compile_text(t)["when"]
        except Exception as e:
            print("ERR ", fact, "|", p, "|", e); fail += 1; continue
        if w.get("fact") != fact:
            fail += 1; print("FAIL", fact, "|", p, "->", json.dumps(w))
print("feature phrasing failures:", fail)
