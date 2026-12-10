"""Keyword-table features (Rule Language 1.6 and 2) and built-in facts.

Each feature is a declarative spec; one generic function computes any of them
from the night's history (every valid, non-duplicate processed event, seq order).
"""
from .util import MISSING, get_path, jtype, is_num, dhaka_dt, MONEY_OUT
from datetime import date

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def _failed(e):
    return e.get("success") is False


def _succeeded(e):
    return e.get("success") is True


def _big(e):
    a = e.get("amount")
    return is_num(a) and a >= 10000


def _small(e):
    a = e.get("amount")
    return is_num(a) and a <= 100


def _new_payee(e):
    return get_path(e, "counterparty.first_seen") is MISSING


def F(agg, types, key, window=None, inc=False, field=None, flt=None):
    return dict(agg=agg, types=set(types), key=key, window=window, inc=inc,
                field=field, flt=flt)


FEATURES = {
    "f.agents_90m": F("distinct", ["MFS_CASHOUT"], "account_id", 90, True, "agent_id"),
    "f.bills_20m": F("count", ["BILL_PAY"], "account_id", 20),
    "f.card_30m": F("count", ["CARD_TXN"], "card_id", 30),
    "f.card_cnt_5m": F("count", ["CARD_TXN"], "card_id", 5),
    "f.card_count_10m": F("count", ["CARD_TXN"], "card_id", 10),
    "f.card_max_120m": F("max", ["CARD_TXN"], "card_id", 120, True, "amount"),
    "f.card_max_30m": F("max", ["CARD_TXN"], "card_id", 30, False, "amount"),
    "f.card_txn_15m": F("count", ["CARD_TXN"], "card_id", 15),
    "f.cash_count_60m": F("count", ["MFS_CASHOUT"], "customer.id", 60),
    "f.cash_max_45m": F("max", ["MFS_CASHOUT"], "account_id", 45, False, "amount"),
    "f.cashouts_10m": F("count", ["MFS_CASHOUT"], "account_id", 10),
    "f.cp_senders_30m": F("distinct", ["TRANSFER"], "counterparty.account_id", 30, True, "account_id"),
    "f.cust_amt_60m": F("sum", ["TRANSFER", "LOGIN"], "customer.id", 60, False, "amount"),
    "f.dev_big_60m": F("count", ["TRANSFER", "MFS_CASHOUT"], "device_id", 60, flt=_big),
    "f.dev_fail_30m": F("count", ["LOGIN"], "device_id", 30, flt=_failed),
    "f.dev_people_60m": F("distinct", ["LOGIN", "TRANSFER"], "device_id", 60, False, "customer.id"),
    "f.devices_60m": F("distinct", ["LOGIN"], "customer.id", 60, False, "device_id"),
    "f.failed_25m": F("count", ["LOGIN"], "customer.id", 25, flt=_failed),
    "f.last_memo": F("latest", ["TRANSFER"], "account_id", field="memo"),
    "f.last_out_memo": F("latest", ["TRANSFER", "MFS_CASHOUT"], "account_id", field="memo"),
    "f.last_reset_method": F("latest", ["PASSWORD_RESET"], "customer.id", field="method"),
    "f.mins_since_device_change": F("since", ["DEVICE_CHANGE"], "customer.id"),
    "f.mins_since_fail": F("since", ["LOGIN"], "customer.id", flt=_failed),
    "f.mins_since_login": F("since", ["LOGIN"], "customer.id", flt=_succeeded),
    "f.mins_since_out": F("since", OUT, "account_id"),
    "f.mins_since_reset": F("since", ["PASSWORD_RESET"], "customer.id"),
    "f.mins_since_sim_swap": F("since", ["SIM_SWAP"], "customer.id"),
    "f.new_device": F("latest", ["DEVICE_CHANGE"], "customer.id", field="new_device_id"),
    "f.out_cnt_60m": F("count", OUT, "account_id", 60),
    "f.out_new_sum_90m": F("sum", ["TRANSFER"], "account_id", 90, False, "amount", _new_payee),
    "f.out_sum_30m_inc": F("sum", OUT, "account_id", 30, True, "amount"),
    "f.payers_60m": F("distinct", ["TRANSFER"], "counterparty.account_id", 60, False, "account_id"),
    "f.senders_15m": F("distinct", ["TRANSFER"], "counterparty.account_id", 15, True, "account_id"),
    "f.senders_to_cp_60m": F("distinct", ["TRANSFER"], "counterparty.account_id", 60, True, "account_id"),
    "f.small_card_10m": F("count", ["CARD_TXN"], "card_id", 10, flt=_small),
    "f.tr_max_60m": F("max", ["TRANSFER"], "account_id", 60, False, "amount"),
}
for n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{n}m"] = F("count", ["LOGIN"], "customer.id", n, flt=_failed)
for n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{n}m"] = F("count", OUT, "account_id", n)
for n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{n}m"] = F("sum", OUT, "account_id", n, False, "amount")

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def _hkey(v):
    return (jtype(v), v)


def compute_feature(name, ev, history):
    spec = FEATURES[name]
    key = get_path(ev, spec["key"])
    if key is MISSING:
        return MISSING
    t = ev["_t"]
    kt = _hkey(key)

    def qualifies(e):
        if e["type"] not in spec["types"]:
            return False
        k = get_path(e, spec["key"])
        if k is MISSING or _hkey(k) != kt:
            return False
        if spec["flt"] and not spec["flt"](e):
            return False
        if spec["window"] is not None:
            if not (t - spec["window"] * 60 <= e["_t"] <= t):
                return False
        return True

    agg = spec["agg"]
    if agg in ("latest", "since"):
        last = None
        for e in reversed(history):
            if qualifies(e):
                last = e
                break
        if last is None:
            return MISSING
        if agg == "since":
            return (t - last["_t"]) // 60
        v = get_path(last, spec["field"])
        return v

    items = [e for e in history if qualifies(e)]
    if spec["inc"] and qualifies(ev):
        items.append(ev)
    if agg == "count":
        return len(items)
    if agg == "distinct":
        vals = set()
        for e in items:
            v = get_path(e, spec["field"])
            if v is not MISSING:
                vals.add(_hkey(v))
        return len(vals)
    if agg == "sum":
        s = 0
        for e in items:
            v = e.get(spec["field"])
            if is_num(v):
                s += v
        return s
    if agg == "max":
        vals = [e.get(spec["field"]) for e in items if is_num(e.get(spec["field"]))]
        return max(vals) if vals else MISSING
    return MISSING


def compute_builtin(name, ev, sess, avail_before):
    typ = ev["type"]
    out = typ in MONEY_OUT
    if name == "account.balance":
        return avail_before if out else MISSING
    if name == "txn.hour":
        return dhaka_dt(ev["_t"]).hour if out else MISSING
    if name == "txn.geo_is_home":
        if not out or ev.get("geo") is None:
            return MISSING
        home = get_path(ev, "customer.home_geo")
        return ev["geo"] == home if home is not MISSING else False
    if name == "txn.amount_pct_of_monthly_avg":
        if not out:
            return MISSING
        avg = get_path(ev, "customer.avg_monthly_out")
        avg = avg if isinstance(avg, int) else 0
        return (ev["amount"] * 100) // max(1, avg)
    if typ != "TRANSFER":
        return MISSING
    cp = ev.get("counterparty") or {}
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return MISSING
        try:
            d0 = date.fromisoformat(fs)
        except ValueError:
            return MISSING
        return (dhaka_dt(ev["_t"]).date() - d0).days
    if name == "counterparty.confirmed_fraud":
        return cp.get("account_id") in sess.fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        cid = get_path(ev, "customer.id")
        acc = cp.get("account_id")
        for e in reversed(sess.history):
            if (e["type"] == "BENEFICIARY_ADD" and get_path(e, "customer.id") == cid
                    and get_path(e, "beneficiary.account_id") == acc):
                return (ev["_t"] - e["_t"]) // 60
        return MISSING
    return MISSING
