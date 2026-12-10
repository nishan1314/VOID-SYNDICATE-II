"""Strict evaluation of compiled conditions (Rule Language 1.3 and 1.4)."""
import unicodedata
from .util import MISSING, jtype, is_int

UNDEFINED_PREFIX = "undefined."


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def _same(a, b):
    ta, tb = jtype(a), jtype(b)
    return ta == tb and a == b


def eval_leaf(v, op, value):
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False
    if op == "eq":
        return _same(v, value)
    if op == "neq":
        if jtype(v) != jtype(value):
            return False
        return v != value
    if op in ("gt", "gte", "lt", "lte"):
        if not (is_int(v) or (isinstance(v, float))) or isinstance(v, bool):
            return False
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return {"gt": v > value, "gte": v >= value, "lt": v < value, "lte": v <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_same(v, x) for x in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(value, list):
            return False
        nv = _norm(v)
        return any(isinstance(x, str) and _norm(x) in nv for x in value)
    return False


def evaluate(cond, lookup):
    """lookup(fact_name) -> value or MISSING."""
    if "all" in cond:
        return all(evaluate(c, lookup) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, lookup) for c in cond["any"])
    if "not" in cond:
        return not evaluate(cond["not"], lookup)
    return eval_leaf(lookup(cond["fact"]), cond["op"], cond.get("value"))


def facts_of(cond, acc):
    if "all" in cond:
        for c in cond["all"]:
            facts_of(c, acc)
    elif "any" in cond:
        for c in cond["any"]:
            facts_of(c, acc)
    elif "not" in cond:
        facts_of(cond["not"], acc)
    else:
        if cond["fact"] not in acc:
            acc.append(cond["fact"])
    return acc
