"""Per-night state, ordering/buffering, and the decision pipeline (PS 6, 10)."""
import asyncio
import json
import logging

from .util import MISSING, MONEY_IN, MONEY_OUT, get_path, parse_ts, dhaka_dt
from .features import FEATURES, BUILTINS, compute_feature, compute_builtin
from .evaluator import evaluate, facts_of
from . import compiler

log = logging.getLogger("nightwatch")

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def canonical(ev):
    d = {k: v for k, v in ev.items() if k != "received_at"}
    return json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Ruleset:
    def __init__(self, raw, compiled):
        self.raw = raw
        self.default = raw.get("default") or {"decision": "APPROVE", "reason": "NONE"}
        self.version = raw.get("version")
        # compiled: list of dict(id, priority, enabled, when, then, stop)
        self.rules = sorted([r for r in compiled if r["enabled"]],
                            key=lambda r: (r["priority"], r["id"]))
        names = []
        for r in self.rules:
            facts_of(r["when"], names)
        self.fact_names = [n for n in names if n in FEATURES or n in BUILTINS]


class Session:
    def __init__(self, sid, cfg):
        self.sid = sid
        self.gap_ms = cfg.get("gap_timeout_ms", 1500)
        self.capacity = cfg.get("hold_capacity_per_hour", 0)
        self.accounts = {}
        for a in cfg.get("accounts", []):
            self.accounts[a["account_id"]] = {"balance": a["balance"],
                                              "customer_id": a["customer_id"]}
        self.frozen = set()
        self.holds = {}          # seq -> dict(account, amount, internal_to, open)
        self.decisions = {}      # seq -> (type, decision)
        self.hold_used = {}      # (date, hour) -> count
        self.fraud_payees = set()
        self.history = []
        self.events_by_seq = {}
        self.ruleset = Ruleset({"default": cfg.get("rules", {}).get("default")
                                or {"decision": "APPROVE", "reason": "NONE"}}, [])
        self.next_seq = 1
        self.responses = {}      # seq -> (status, body)
        self.payloads = {}       # seq -> canonical
        self.given_up = set()
        self.buffer = {}         # seq -> (canon, ev, future)
        self.timer = None

    # ---------------- ordering ----------------
    async def submit(self, ev):
        seq = ev["seq"]
        canon = canonical(ev)
        if seq in self.responses:
            if self.payloads[seq] == canon:
                return self.responses[seq]
            return 409, {"error": "PAYLOAD_MISMATCH"}
        if seq in self.given_up or seq < self.next_seq:
            return 409, {"error": "STALE_SEQ"}
        if seq in self.buffer:
            c, _, fut = self.buffer[seq]
            if c != canon:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return await asyncio.shield(fut)
        if seq == self.next_seq:
            res = self._process(ev, canon)
            self._drain()
            # progress made: restart the gap clock for whatever is still missing
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self._arm_timer()
            return res
        fut = asyncio.get_running_loop().create_future()
        self.buffer[seq] = (canon, ev, fut)
        self._arm_timer()
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout=7.0)
        except asyncio.TimeoutError:
            # safety net: never exceed the 8 s limit
            self._give_up_gap()
            if fut.done():
                return fut.result()
            return 409, {"error": "STALE_SEQ"}

    def _drain(self):
        while self.next_seq in self.buffer:
            canon, ev, fut = self.buffer.pop(self.next_seq)
            res = self._process(ev, canon)
            if not fut.done():
                fut.set_result(res)

    def _arm_timer(self):
        if not self.buffer:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            return
        if self.timer is None:
            loop = asyncio.get_running_loop()
            self.timer = loop.call_later(self.gap_ms / 1000.0, self._on_timer)

    def _on_timer(self):
        self.timer = None
        self._give_up_gap()
        self._arm_timer()

    def _give_up_gap(self):
        if not self.buffer or self.next_seq in self.buffer:
            self._drain()
            return
        lowest = min(self.buffer)
        # seqs below next_seq with no stored response are given up (STALE_SEQ)
        log.info("session %s gave up seqs %s..%s", self.sid, self.next_seq, lowest - 1)
        self.next_seq = lowest
        self._drain()

    # ---------------- processing ----------------
    def _process(self, ev, canon):
        seq = ev["seq"]
        ev = dict(ev)
        ev["_t"] = parse_ts(ev["ts"])
        try:
            status, body = self._handle(ev)
        except Exception:  # never crash a night; answer something sane
            log.exception("processing failed for %s seq %s", self.sid, seq)
            status, body = 200, dict(ACK)
        self.responses[seq] = (status, body)
        self.payloads[seq] = canon
        self.history.append(ev)
        self.events_by_seq[seq] = ev
        self.next_seq = seq + 1
        return status, body

    def _compile(self, raw):
        try:
            compiled = compiler.compile_ruleset(raw)
        except Exception:
            log.exception("compile failed")
            compiled = None
        if compiled is None:
            return None
        return Ruleset(raw, compiled)

    def _handle(self, ev):
        t = ev["type"]
        if t == "SESSION_START":
            rs = self._compile(ev["config"]["rules"])
            if rs is None:
                return 422, {"error": "COMPILATION_FAILED"}
            self.ruleset = rs
            return 200, dict(ACK)
        if t == "RULES_UPDATE":
            rs = self._compile(ev["rules"])
            if rs is None:
                return 422, {"error": "COMPILATION_FAILED"}
            self.ruleset = rs
            return 200, dict(ACK)
        if t == "ANALYST_VERDICT":
            self._verdict(ev)
            return 200, dict(ACK)
        if t in MONEY_IN:
            acct = self.accounts[ev["account_id"]]
            acct["balance"] += ev["amount"]
            self.decisions[ev["seq"]] = (t, "APPROVE")
            return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                         "actions": [], "balance_after": acct["balance"], "facts": {},
                         "explanation": f"Money in: credited {ev['amount']} Taka."}
        if t in MONEY_OUT:
            return 200, self._money_out(ev)
        return 200, dict(ACK)

    def _verdict(self, ev):
        ref = ev["ref_seq"]
        verdict = ev["verdict"]
        h = self.holds.get(ref)
        if h and h["open"]:
            h["open"] = False
            if verdict == "FRAUD":
                self.accounts[h["account"]]["balance"] += h["amount"]
            else:
                if h["internal_to"] and h["internal_to"] in self.accounts:
                    self.accounts[h["internal_to"]]["balance"] += h["amount"]
        if verdict == "FRAUD":
            refev = self.events_by_seq.get(ref)
            if refev is not None and refev["type"] == "TRANSFER" and ref < ev["seq"]:
                cp = get_path(refev, "counterparty.account_id")
                if cp is not MISSING:
                    self.fraud_payees.add(cp)

    def _money_out(self, ev):
        seq = ev["seq"]
        aid = ev["account_id"]
        acct = self.accounts[aid]
        amount = ev["amount"]
        avail = acct["balance"]

        def resp(decision, reasons, matched, actions, facts, expl):
            return {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
                    "actions": actions, "balance_after": acct["balance"], "facts": facts,
                    "explanation": expl}

        if aid in self.frozen:
            self.decisions[seq] = (ev["type"], "DECLINE")
            return resp("DECLINE", ["ACCOUNT_FROZEN"], [], [], {},
                        f"DECLINE: account {aid} is frozen.")
        if avail < amount:
            self.decisions[seq] = (ev["type"], "DECLINE")
            return resp("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], {},
                        f"DECLINE: available balance {avail} is lower than amount {amount}.")

        rs = self.ruleset
        cache = {}

        def lookup(name):
            if name in cache:
                return cache[name]
            if name.startswith("event."):
                v = get_path(ev, name[6:])
            elif name in FEATURES:
                v = compute_feature(name, ev, self.history)
            elif name in BUILTINS:
                v = compute_builtin(name, ev, self, avail)
            else:
                v = MISSING
            if v is None:
                v = MISSING
            cache[name] = v
            return v

        matched = []
        for r in rs.rules:
            if evaluate(r["when"], lookup):
                matched.append(r)
                if r["stop"]:
                    break
        facts = {}
        for n in rs.fact_names:
            v = lookup(n)
            facts[n] = None if v is MISSING else v

        if matched:
            decision = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY[d])
            reasons = []
            # only rules whose decision is the winning decision contribute reasons
            for r in matched:
                if r["then"]["decision"] != decision:
                    continue
                rc = r["then"]["reason"]
                if rc != "NONE" and rc not in reasons:
                    reasons.append(rc)
            if not reasons:
                reasons = ["NONE"]
        else:
            decision = rs.default.get("decision", "APPROVE")
            reasons = [rs.default.get("reason", "NONE")]
        matched_ids = [r["id"] for r in matched]

        if decision == "HOLD":
            d = dhaka_dt(ev["_t"])
            hk = (d.date().isoformat(), d.hour)
            used = self.hold_used.get(hk, 0)
            if used >= self.capacity:
                decision = "APPROVE"
                reasons = ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.hold_used[hk] = used + 1

        actions = []
        if decision == "DECLINE" and any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze")
                                         for r in matched):
            actions = [{"type": "FREEZE", "account_id": aid}]
            self.frozen.add(aid)

        internal_to = None
        if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
            internal_to = get_path(ev, "counterparty.account_id")
            if internal_to is MISSING:
                internal_to = None
        if decision == "APPROVE":
            acct["balance"] -= amount
            if internal_to in self.accounts:
                self.accounts[internal_to]["balance"] += amount
        elif decision == "HOLD":
            acct["balance"] -= amount
            self.holds[seq] = {"account": aid, "amount": amount, "internal_to": internal_to,
                               "open": True}
        self.decisions[seq] = (ev["type"], decision)

        fact_str = ", ".join(f"{k}={json.dumps(v)}" for k, v in facts.items())
        if matched_ids:
            expl = f"{decision} by {', '.join(matched_ids)} ({', '.join(reasons)})"
        else:
            expl = f"{decision}: no rule matched, default ({', '.join(reasons)})"
        if fact_str:
            expl += f"; facts: {fact_str}."
        return resp(decision, reasons, matched_ids, actions, facts, expl)
