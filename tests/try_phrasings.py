import sys, json
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nightwatch.compiler import compile_text
T=[
"Hold it for the analysts as an account takeover if all of these hold: the customer's SIM was swapped 30 minutes ago or less, the amount is at least 10000 Taka, and the payment is not made from the customer's home city. Keep checking the rest.",
"When either both the customer is elderly and the amount is 20000 or more, or the memo contains any of these, ignoring case: \"otp\", \"bkash agent\", hold it as a social engineering scam. Then keep checking the rest.",
"Decline it with no fraud reason, and don't check any further rules, if it is not the case that any one of these is true: the rail is one of \"NPSB\", \"BEFTN\" or \"RTGS\"; the amount is less than 100.",
"If the account balance just before this payment is less than 500 Taka and the amount is more than 400, approve it as card testing and keep checking the rest.",
"If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 25 minutes before this one is 3 or more, hold it as an account takeover, and keep checking the rest.",
"If the transfer's memo is something other than \"rent\", decline it as mule activity and freeze the account, and don't check any further rules.",
"If the customer's segment is one of these: \"ELDERLY\", \"STUDENT\", hold it as a social engineering scam and keep checking the rest.",
"If the amount is 5000 Taka or more and the transfer is to a payee this customer has already paid before, approve it with no fraud reason and keep checking the rest.",
"Approve it with no fraud reason and keep checking the rest when the customer's average monthly outgoing amount is 0.",
"If the number of transfers or logins worth ... ",
"If the new device from the customer's latest device change is \"D-77\", hold it as an account takeover and keep checking the rest.",
"If the card payment is made online and the merchant's country is not equal to \"BD\", decline it as card testing and keep checking the rest.",
"If the minutes since the customer's latest password reset is 15 or less, hold it as an account takeover and keep checking the rest.",
"If the amount is at least 300 percent of the customer's average monthly outgoing amount, hold it as an account takeover and keep checking the rest.",
"If the hour of the transaction is 2 or more and less than 5... ",
"If the event's hour on the Dhaka clock is less than 5, hold it as an account takeover and keep checking the rest.",
]
for t in T:
    if t.endswith("... "): continue
    try: print(json.dumps(compile_text(t)))
    except Exception as e: print("ERR", e)
