"""Deterministic compiler: spoken English rule text -> exact compiled rule.

Follows the desk's conventions (Rule Language 1.7): numbers in digits, open
values in double quotes, fixed boundary words, fixed outcome words, explicit
grouping words, and every fact named by its keyword-table meaning.

Pipeline: protect quoted strings / parentheses / kind lists / value lists ->
extract the outcome -> split the condition into all/any/not groups -> map each
leaf to (fact, op, value) by matching cue words against the keyword table.
A leaf naming something the table does not define compiles to an
"undefined.*" fact, which always reads as missing (Rule Language 1.6 item 5).
"""
import logging
import os
import re

from .features import FEATURES

log = logging.getLogger("nightwatch.compiler")

OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
_CACHE = {}


class CompileError(Exception):
    pass


# --------------------------------------------------------------------------
# protection of atoms
# --------------------------------------------------------------------------
KIND_WORDS = [
    (r"outgoing payments?", "OUT"),
    (r"(?:mfs|mobile financial services?) cash[- ]?outs?", "MFS_CASHOUT"),
    (r"cash[- ]?outs?", "MFS_CASHOUT"),
    (r"card payments?|card transactions?|card txns?", "CARD_TXN"),
    (r"bill payments?|bill pays?", "BILL_PAY"),
    (r"(?:money )?transfers?", "TRANSFER"),
    (r"failed log[- ]?ins?|failed logins?", "LOGIN"),
    (r"successful log[- ]?ins?", "LOGIN"),
    (r"log[- ]?ins?|logins?|login attempts?|sign[- ]?ins?", "LOGIN"),
    (r"sim swaps?|sim card (?:swaps?|replacements?|changes?)", "SIM_SWAP"),
    (r"password resets?", "PASSWORD_RESET"),
    (r"device changes?", "DEVICE_CHANGE"),
    (r"beneficiary adds?|beneficiary additions?", "BENEFICIARY_ADD"),
]
KIND_ALT = "|".join(f"(?:{p})" for p, _ in KIND_WORDS)
KIND_ITEM = rf"(?:an? |the )?(?:{KIND_ALT})"
KIND_LIST_RE = re.compile(
    rf"\b{KIND_ITEM}(?:\s*,\s*{KIND_ITEM})*(?:\s*,?\s+(?:or|and)\s+{KIND_ITEM})\b")
KIND_ONE_RE = re.compile(rf"\b{KIND_ITEM}\b")


def kinds_of(text):
    ks = set()
    for p, k in KIND_WORDS:
        for _ in re.finditer(rf"\b(?:{p})\b", text):
            if k == "OUT":
                ks |= OUT
            else:
                ks.add(k)
    return ks


class Ctx:
    def __init__(self):
        self.q = []      # quoted strings
        self.p = []      # parenthesised text
        self.k = []      # kind lists (set, raw text)
        self.l = []      # value lists (raw items)

    def put(self, store, tag, val):
        store.append(val)
        return f" {tag}{len(store) - 1}§ "


def protect_quotes(text, ctx):
    text = text.replace("“", '"').replace("”", '"')

    def rq(m):
        return ctx.put(ctx.q, "Q", m.group(1))
    return re.sub(r'"([^"]*)"', rq, text)


def protect_parens(text, ctx):
    def rp(m):
        return ctx.put(ctx.p, "P", m.group(1))
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\(([^()]*)\)", rp, text)
    return text


VALUE_ITEM = r"(?:Q\d+§|-?\d+\+?|true|false|null|[a-z][a-z0-9_+\-']*(?: [a-z][a-z0-9_+\-']*){0,2})"
LIST_OPENERS = (r"(?:is|are|was|be)?\s*(?:not\s+)?(?:one of|none of|any of|contains any of)"
                r"(?:\s+(?:these|the following|the values|the words|these values|these words))?"
                r"(?:\s*,\s*ignoring case)?\s*:?")


def protect_value_lists(text, ctx):
    # empty lists
    text = re.sub(r"(one of|none of|any of)\s+an empty list(?: of [a-z ]+?)?(?:\s*,\s*which is (?:never|always) (?:true|false))?(?=[\s,.;]|$)",
                  lambda m: f"{m.group(1)} " + ctx.put(ctx.l, "L", []), text)
    item = r"\s*(Q\d+§|-?\d+\+?|true|false|null|the number -?\d+|the string Q\d+§)"
    pat = re.compile(
        r"((?:\bone of|\bnone of|\bany of)(?:\s+(?:these|the following|the values|these values|the words|these words))?"
        r"(?:\s*,\s*ignoring case)?\s*:?)"
        rf"((?:{item})(?:\s*,{item})*(?:\s*,?\s*\b(?:or|and)\b{item})?)")

    def rl(m):
        raw = m.group(2)
        items = re.findall(r"the number -?\d+|the string Q\d+§|Q\d+§|-?\d+\+?|true|false|null", raw)
        return m.group(1).replace(":", " ").replace(",", " ") + ctx.put(ctx.l, "L", items)
    text = pat.sub(rl, text)
    # plain-word enum lists, e.g. "is one of rtgs or npsb", "is one of elderly or student"
    enum_word = r"(?:npsb|beftn|rtgs|internal|online|pos|students?|salaried|business|elderly|expat famil(?:y|ies)|general|fraud|legit|18-25|26-35|36-45|46-59|60\+)"
    pat2 = re.compile(
        r"((?:\bone of|\bnone of)(?:\s+(?:these|the following))?\s*:?)"
        rf"(\s*{enum_word}(?:\s*,\s*{enum_word})*(?:\s*,?\s*\b(?:or|and)\b\s*{enum_word})?)\b")

    def rl2(m):
        items = re.findall(enum_word, m.group(2))
        return m.group(1).replace(":", " ").replace(",", " ") + ctx.put(ctx.l, "L", items)
    text = pat2.sub(rl2, text)
    return text


def protect_kinds(text, ctx):
    def rk(m):
        return ctx.put(ctx.k, "K", (kinds_of(m.group(0)), m.group(0)))
    return KIND_LIST_RE.sub(rk, text)


# --------------------------------------------------------------------------
# outcome
# --------------------------------------------------------------------------
REASONS = [
    (r"account takeovers?", "ACCOUNT_TAKEOVER"),
    (r"mule activity|mule", "MULE_ACTIVITY"),
    (r"social engineering scams?|social engineering", "SOCIAL_ENGINEERING_SCAM"),
    (r"card testing", "CARD_TESTING"),
    (r"dormant reactivations?|dormant reactivation", "DORMANT_REACTIVATION"),
]


def extract_outcome(t):
    """t is lower-case, quotes protected. Returns (decision, reason, freeze, stop, rest)."""
    spans = []
    dec = None
    m = re.search(r"\b(approve|hold|decline)s?\s+(?:it|this|the (?:payment|transaction|event|transfer|request|cash-?out))\b"
                  r"(?:\s+for (?:the )?(?:analysts?|review|analyst review))?", t)
    if not m:
        m = re.search(r"\b(?:should|must|will|we)\s+(?:be\s+)?(approve|hold|decline|approved|held|declined)\b"
                      r"(?:\s+for (?:the )?analysts?)?", t)
    if not m:
        m = re.search(r"\b(approve|decline)\b|\bhold\b(?!\s*:)(?! true)", t)
    if not m:
        raise CompileError("no decision")
    w = (m.group(1) if m.lastindex else m.group(0)) or m.group(0)
    dec = "APPROVE" if w.startswith("approv") else "DECLINE" if w.startswith("declin") else "HOLD"
    spans.append(m.span())

    reason = None
    m = re.search(r"\bwith no fraud reason\b|\bno fraud reason\b", t)
    if m:
        reason = "NONE"
        spans.append(m.span())
    else:
        for p, code in REASONS:
            m = re.search(rf"\b(?:as|for|flagged as|under)\s+(?:an?\s+|the\s+)?(?:{p})\b", t)
            if m:
                reason = code
                spans.append(m.span())
                break
        if reason is None:
            for p, code in REASONS:
                m = re.search(rf"\b(?:{p})\b", t)
                if m:
                    reason = code
                    spans.append(m.span())
                    break
    if reason is None:
        raise CompileError("no reason")

    freeze = False
    m = re.search(r"\b(?:and\s+)?(?:also\s+)?freez(?:e|es|ing)\s+(?:the|their|this|that)?\s*account\b", t)
    if m:
        freeze = True
        spans.append(m.span())

    stop = None
    m = re.search(r"\b(?:and\s+)?(?:then\s+)?(?:don'?t|do not|dont|never)\s+(?:check|evaluate|look at)\s+any\s+(?:further|more|other|later)\s+rules?\b", t)
    if m:
        stop = True
        spans.append(m.span())
    else:
        m = re.search(r"\b(?:and\s+)?(?:then\s+)?(?:keep|continue)\s+checking\s+(?:the\s+)?(?:rest|remaining|other)(?:\s+(?:of\s+the\s+)?rules)?\b", t)
        if m:
            stop = False
            spans.append(m.span())
    if stop is None:
        stop = False

    # remove spans
    spans.sort()
    pieces, last = [], 0
    for a, b in spans:
        if a >= last:
            pieces.append(t[last:a])
            last = b
    pieces.append(t[last:])
    rest = " ‖ ".join(pieces)
    if dec != "DECLINE":
        freeze = False
    return dec, reason, freeze, stop, rest


FILLER = {"and", "then", "also", "it", "once", "that", "this", "matches", "match", "matched",
          "if", "when", "in", "case", "the", "so", "finally", "do", "rule", "applies", "happens",
          "we", "should", "you", "for", "analysts", "analyst", "to", "be", "is", "a", "an", "as",
          "after", "on", "of", "those", "all", "both", "these", "true", "are", "met", "whenever"}


def is_filler(piece):
    words = re.findall(r"[a-z'’]+|[A-Z]\d+§|§", piece)
    words = [w for w in words if w not in ("'", "’")]
    return all(w in FILLER for w in words)


def condition_text(rest):
    parts = [p for p in rest.split("‖")]
    # sentences inside pieces
    chunks = []
    for p in parts:
        for s in re.split(r"(?<=[.!?])\s+", p):
            if not is_filler(s):
                chunks.append(s)
    if not chunks:
        return ""
    cleaned = []
    for c in chunks:
        c = c.strip(" ,.;:")
        c = re.sub(r"^(?:and\s+|then\s+|so\s+)+", "", c)
        c = re.sub(r"^(?:if|when|whenever|where|provided that|in case|only if|only when)\b\s*", "", c)
        c = re.sub(r"[\s,]*(?:then|and|,)\s*$", "", c)
        c = re.sub(r"\b(?:once that matches|once it matches|if it matches|when that happens|in that case)\b", "", c)
        c = c.strip(" ,.;:")
        if c and not is_filler(c):
            cleaned.append(c)
    return ", and ".join(cleaned)


# --------------------------------------------------------------------------
# structure
# --------------------------------------------------------------------------
TOKEN_RE = re.compile(r"[A-Z]\d+§|ORMORE|ORLESS|ORNULL|INCCUR|EXCCUR|-?\d+\+?|[a-z][a-z0-9_'’\-]*|[,;:]")
LIST_OPEN_RE = re.compile(
    r"((?:[a-z'’]+\s+){0,6}?)(?:things|conditions|following|these)((?:\s+[a-z'’]+){0,4}?)\s*:")


def _tokens(s):
    return TOKEN_RE.findall(s)


def _join(toks):
    return " ".join(toks)


def split_top(toks):
    """Split tokens on depth-0 separators. Returns (parts, conj) where conj in {"and","or",None}."""
    parts, cur, stack, conj = [], [], [], set()
    i = 0
    while i < len(toks):
        tk = toks[i]
        if tk == ":" and not stack:
            # list opener at depth 0: the rest belongs to it
            cur.extend(toks[i:])
            break
        if tk == "both":
            stack.append("and")
            cur.append(tk)
        elif tk == "either":
            stack.append("or")
            cur.append(tk)
        elif tk in ("and", "or"):
            if stack and stack[-1] == tk:
                stack.pop()
                cur.append(tk)
            elif stack:
                cur.append(tk)
            else:
                conj.add(tk)
                parts.append(cur)
                cur = []
        elif tk in (",", ";") and not stack:
            parts.append(cur)
            cur = []
        else:
            cur.append(tk)
        i += 1
    parts.append(cur)
    parts = [p for p in parts if p and not is_filler(_join(p))]
    c = None
    if "or" in conj and "and" not in conj:
        c = "or"
    elif conj:
        c = "and"
    return parts, c


STRIP_LEAD = re.compile(r"^(?:and|also|then|on top of (?:that|those|this|these|both of those|all of those)|"
                        r"in addition|additionally|as well as|plus|what is more|moreover|finally|lastly|"
                        r"if|when|whenever|where|that)\b\s*")


def parse_cond(s, ctx, depth=0):
    if depth > 12:
        raise CompileError("too deep")
    s = s.strip(" ,.;")
    prev = None
    while prev != s:
        prev = s
        s = STRIP_LEAD.sub("", s).strip(" ,.;")
    # empty groups
    if re.search(r"empty list of conditions|empty group|no conditions", s):
        if re.search(r"\b(any|at least one|either)\b", s) and not re.search(r"\ball of\b", s):
            return {"any": []}
        return {"all": []}
    toks = _tokens(s)
    parts, conj = split_top(toks)
    if len(parts) > 1:
        err = None
        try:
            kids = [parse_cond(_join(p), ctx, depth + 1) for p in parts]
        except CompileError as e:
            kids, err = None, e
        if kids is None or any(_has_frag(k) for k in kids):
            # the separator may belong inside one description ("logged in or made transfers")
            try:
                leaf = parse_leaf(s, ctx)
                if not _has_undefined(leaf):
                    return leaf
            except CompileError:
                pass
            if kids is None:
                raise err
        return {"any": kids} if conj == "or" else {"all": kids}
    m = re.match(r"^(?:it\s+is|it's|it’s|it\s+was)\s+not\s+the\s+case\s+that\s+(.*)$", s)
    if m:
        return {"not": parse_cond(m.group(1), ctx, depth + 1)}
    if not parts:
        raise CompileError("empty condition")
    toks = parts[0]
    s = _join(toks)
    # list opener "three things come together: a, b, and c"
    if ":" in toks:
        i = toks.index(":")
        head = _join(toks[:i])
        body = toks[i + 1:]
        if re.search(r"\b(things|conditions|following|these|those)\b", head):
            is_any = bool(re.search(r"\b(any|at least one|either|one of)\b", head))
            items = _split_list(body)
            kids = [parse_cond(_join(p), ctx, depth + 1) for p in items]
            return {"any": kids} if is_any else {"all": kids}
    if toks and toks[0] == "both":
        inner = toks[1:]
        a, b = _split_pair(inner, "and")
        if a is not None:
            return {"all": [parse_cond(_join(a), ctx, depth + 1), parse_cond(_join(b), ctx, depth + 1)]}
    if toks and toks[0] == "either":
        inner = toks[1:]
        a, b = _split_pair(inner, "or")
        if a is not None:
            return {"any": [parse_cond(_join(a), ctx, depth + 1), parse_cond(_join(b), ctx, depth + 1)]}
    return parse_leaf(s, ctx)


def _has_undefined(c):
    if "all" in c:
        return any(_has_undefined(k) for k in c["all"])
    if "any" in c:
        return any(_has_undefined(k) for k in c["any"])
    if "not" in c:
        return _has_undefined(c["not"])
    return c["fact"].startswith("undefined.")


def _has_frag(c):
    if "all" in c:
        return any(_has_frag(k) for k in c["all"])
    if "any" in c:
        return any(_has_frag(k) for k in c["any"])
    if "not" in c:
        return _has_frag(c["not"])
    return bool(c.get("_frag"))


def _split_pair(toks, word):
    stack = []
    for i, tk in enumerate(toks):
        if tk == "both":
            stack.append("and")
        elif tk == "either":
            stack.append("or")
        elif tk in ("and", "or"):
            if stack and stack[-1] == tk:
                stack.pop()
            elif not stack and tk == word:
                return toks[:i], toks[i + 1:]
    return None, None


def _split_list(toks):
    items, cur, stack = [], [], []
    for tk in toks:
        if tk == "both":
            stack.append("and")
        elif tk == "either":
            stack.append("or")
        if tk in (",", ";") and not stack:
            items.append(cur)
            cur = []
            continue
        if tk in ("and", "or"):
            if stack and stack[-1] == tk:
                stack.pop()
            elif not stack and not cur:
                continue
        cur.append(tk)
    items.append(cur)
    out = []
    for it in items:
        while it and it[0] in ("and", "or"):
            it = it[1:]
        if it and not is_filler(_join(it)):
            out.append(it)
    # a final "x and y" without comma: split on depth-0 and/or of last item if no comma list
    if len(out) == 1:
        parts, _ = split_top(out[0])
        if len(parts) > 1:
            return parts
    return out


# --------------------------------------------------------------------------
# leaves
# --------------------------------------------------------------------------
SEGMENT_WORDS = [(r"students?", "STUDENT"), (r"salaried", "SALARIED"), (r"business(?:es)?", "BUSINESS"),
                 (r"elderly", "ELDERLY"), (r"expat[- ]famil(?:y|ies)|expat", "EXPAT_FAMILY"),
                 (r"general", "GENERAL")]
RAIL_WORDS = {"npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL"}
AGE_BANDS = ["18-25", "26-35", "36-45", "46-59", "60+"]


def _enum_norm(fact, raw):
    """Normalise a plain word to an enum value for a given fact, else None."""
    w = raw.strip().lower()
    if fact == "event.customer.segment":
        for p, v in SEGMENT_WORDS:
            if re.fullmatch(p, w):
                return v
    if fact == "event.rail":
        return RAIL_WORDS.get(w)
    if fact == "event.entry_mode":
        if w in ("online",):
            return "ONLINE"
        if w in ("pos", "point of sale", "in person", "in store"):
            return "POS"
    if fact == "event.customer.age_band":
        if w in AGE_BANDS:
            return w
    if fact == "event.verdict":
        return {"fraud": "FRAUD", "legit": "LEGIT"}.get(w)
    if fact == "event.type":
        ks = kinds_of(w)
        if len(ks) == 1:
            return next(iter(ks))
    return None


def _value_token(tok, ctx):
    tok = tok.strip()
    m = re.fullmatch(r"Q(\d+)§", tok)
    if m:
        return ctx.q[int(m.group(1))]
    m = re.fullmatch(r"the string Q(\d+)§", tok)
    if m:
        return ctx.q[int(m.group(1))]
    m = re.fullmatch(r"(?:the number )?(-?\d+)", tok)
    if m:
        return int(m.group(1))
    if tok == "true":
        return True
    if tok == "false":
        return False
    if tok == "null":
        return None
    return ("WORD", tok)


def _expand(s, ctx):
    """Expanded lower text of a leaf with P and K contents visible (for cue matching)."""
    def rp(m):
        return " (" + ctx.p[int(m.group(1))] + ") "

    def rk(m):
        return " " + ctx.k[int(m.group(1))][1] + " "
    s = re.sub(r"P(\d+)§", rp, s)
    s = re.sub(r"K(\d+)§", rk, s)
    return s


def _leaf_kinds(s, ctx):
    ks = set()
    for m in re.finditer(r"K(\d+)§", s):
        ks |= ctx.k[int(m.group(1))][0]
    exp = _expand(s, ctx)
    plain = re.sub(r"K\d+§", " ", s)
    plain = re.sub(r"P(\d+)§", lambda m: " (" + ctx.p[int(m.group(1))] + ") ", plain)
    ks |= kinds_of(plain)
    if re.search(r"\b(?:failed|fails?|failing) to log ?in|\blog(?:ged)? ?in\b|\blogging in\b|\bsigned in\b", exp):
        ks.add("LOGIN")
    if re.search(r"\bsim\b", exp):
        ks.add("SIM_SWAP")
    if re.search(r"\bpassword\b.*\breset|\breset\b.*\bpassword", exp):
        ks.add("PASSWORD_RESET")
    if re.search(r"\bcashed out\b|\bcash out\b", exp):
        ks.add("MFS_CASHOUT")
    return ks


def _window(exp):
    pats = [r"(\d+)\s+minutes?\s+(?:before|prior|leading up|up to)",
            r"(?:last|past|previous|preceding)\s+(\d+)\s+minutes?",
            r"(\d+)[- ]minute\s+(?:window|period)",
            r"(?:within|in|during|over)\s+(?:the\s+)?(\d+)\s+minutes?\b(?!\s+ago)"]
    for p in pats:
        m = re.search(p, exp)
        if m:
            return int(m.group(1)), m.span()
    return None, None


def _inc(exp):
    if "EXCCUR" in exp:
        return False
    if "INCCUR" in exp:
        return True
    if re.search(r"\b(?:not|without|excluding)\s+(?:counting|including)\s+(?:this|the current)|"
                 r"\bexcluding\s+(?:this|the current)|this one (?:is )?not (?:counted|included)|"
                 r"does not count|doesn't count|not counted", exp):
        return False
    if re.search(r"\bincluding\s+(?:this|the current)|\b(?:this|the current) (?:one|event|payment|transfer|cash-?out|card payment)\s+(?:included|too|as well|counted|also counts)|"
                 r"counting\s+(?:this|the current)|\bas well as\s+(?:this|the current)|up to and including|"
                 r"\bplus (?:this|the current)|\balso count(?:s|ing)? (?:this|the current)|(?:this|the current) one counts", exp):
        return True
    return False


def _key(exp):
    """Which history key does the leaf name?"""
    if re.search(r"\bsame payee|\bthis payee|\bthe payee(?:'s)? account|\bpayee account|\bsame (?:receiving|destination) account|\bto the same\b|\bsent to (?:this|that|the same)\b|\bpaying (?:this|the same)\b|\bthis payee\b|\bthe payee\b", exp):
        return "counterparty.account_id"
    if re.search(r"\bsame card|\bthis card|\bthe card\b|\bthat card\b|\bcard used\b", exp):
        return "card_id"
    if re.search(r"\bsame device|\bthis device|\bthe device\b|\bthat device\b|\bdevice used\b", exp):
        return "device_id"
    if re.search(r"\bsame account|\bthis account|\bthe account\b|\btheir account|\bthat account|\bthe customer's account|\bfrom the account", exp):
        return "account_id"
    if re.search(r"\bcustomer|\bthey\b|\btheir\b|\bthem\b|\bthis person|\bthe person|\bhe\b|\bshe\b", exp):
        return "customer.id"
    return None


def _measure(exp):
    if re.search(r"\bminutes?\s+(?:ago|since|have passed|had passed|passed|elapsed|after)|\bhow many minutes|\bminutes? (?:have|has|had) (?:gone by|passed|elapsed)", exp):
        return "since"
    if re.search(r"\b(?:different|distinct|unique|separate)\b", exp):
        return "distinct"
    if re.search(r"\b(?:largest|biggest|highest|maximum|max|greatest|single largest)\b", exp):
        return "max"
    if re.search(r"\b(?:sum|total|totals|totalled|totaled|add(?:s|ed)? up|altogether|combined|in all|together)\b", exp):
        return "sum"
    if re.search(r"\b(?:latest|most recent|last|previous|prior|preceding|earlier)\b.*\b(?:memo|method|new device|note)\b|\b(?:memo|method|note)\b.*\b(?:latest|most recent|last|previous|prior|preceding|earlier)\b", exp):
        return "latest"
    if re.search(r"\bnumber of\b|\btimes\b|\bhow many\b|\bcount\b|\bmade\b|\bused\b|\bsent\b|\bhad\b|\bhas had\b|\bthere (?:were|was|have been|has been)\b|\bfailed\b|\boccurred\b|\bhappened\b", exp):
        return "count"
    return None


def _filters(exp):
    f = set()
    if re.search(r"\bfail(?:ed|s|ing|ure|ures)?\b|\bunsuccessful|\bdid not (?:succeed|work)|\bdidn't (?:succeed|work)|\bwrong", exp):
        f.add("fail")
    elif re.search(r"\bsuccess(?:ful|fully)?\b|\bsucceeded\b|\bworked\b", exp):
        f.add("success")
    if re.search(r"\b10000\b", exp):
        f.add("big")
    if re.search(r"\b100\b", exp) and re.search(r"(?:100\s+(?:taka\s+)?ORLESS|at most 100\b|no more than 100\b|not more than 100\b|100 taka ORLESS|small)", exp):
        f.add("small")
    if re.search(r"never (?:been )?paid|not paid .*before|new payees?|payees? (?:they|the customer|this customer) (?:had|has) never|first[- ]time payees?|never paid before|unknown payees?|no first[- ]seen|first[_ ]seen (?:is |was )?(?:missing|null|empty)", exp):
        f.add("newpayee")
    return f


def _spec_filter_name(name):
    spec = FEATURES[name]
    fl = spec["flt"]
    if fl is None:
        return set()
    return {"_failed": {"fail"}, "_succeeded": {"success"}, "_big": {"big"},
            "_small": {"small"}, "_new_payee": {"newpayee"}}[fl.__name__]


def _field_for(exp, measure):
    """Field named by distinct / latest features."""
    if measure == "distinct":
        m = re.search(r"\b(?:different|distinct|unique|separate)\s+([a-z\- ]+?)\b(?:that|who|which|have|has|from|used|among|sent|in|were|was|did|made|paid|on|logged|to|across|,|$)", exp)
        w = m.group(1) if m else exp
        if re.search(r"agent", w):
            return "agent_id"
        if re.search(r"device", w):
            return "device_id"
        if re.search(r"customer|people|person|users?|individual", w):
            return "customer.id"
        if re.search(r"account|sender|payer", w):
            return "account_id"
        return None
    if measure == "latest":
        if "new device" in exp:
            return "new_device_id"
        if "method" in exp:
            return "method"
        if "memo" in exp or "note" in exp:
            return "memo"
    return None


def match_feature(exp, kinds, window, ctx_leaf):
    measure = _measure(exp)
    if measure is None:
        return None, "no measure"
    agg = {"since": "since", "distinct": "distinct", "max": "max", "sum": "sum",
           "latest": "latest", "count": "count"}[measure]
    key = _key(exp)
    inc = _inc(exp)
    filt = _filters(exp)
    field = _field_for(exp, measure)

    best, best_score, tie = None, None, False
    for name, spec in FEATURES.items():
        if spec["agg"] != agg:
            continue
        score = 0
        st = spec["types"]
        if kinds:
            if kinds != st:
                # MFS cash-outs mentioned as "cash-outs" + transfers etc.
                score += 10 * len(kinds ^ st)
        else:
            score += 3
        sk = spec["key"]
        if agg == "distinct":
            # key and distinct field
            if field and spec["field"] != field:
                score += 8
            if key and key != sk:
                # "different accounts ... same payee": key cue may be "account"
                if not (sk == "counterparty.account_id" and "payee" in exp):
                    score += 4
        elif key and key != sk:
            score += 6
        elif not key:
            score += 1
        if agg == "latest" and field and spec["field"] != field:
            score += 8
        sf = _spec_filter_name(name)
        if sf != (filt & {"fail", "success", "big", "small", "newpayee"}):
            # "success" cue is weak: logins have 'success' semantics only when filtering
            diff = sf ^ filt
            score += 6 * len(diff)
        if spec["window"] is not None:
            if window is None:
                score += 20
            elif window != spec["window"]:
                score += 100
        elif window is not None:
            score += 5
        if spec["window"] is not None and agg in ("count", "sum", "max", "distinct"):
            if spec["inc"] != inc:
                score += 7
        if best_score is None or score < best_score:
            best, best_score, tie = name, score, False
        elif score == best_score:
            tie = True
    if best is None:
        return None, "no feature"
    if best_score >= 100:
        return None, f"window {window} not defined"
    if best_score >= 12 or tie:
        return None, f"ambiguous ({best}, score {best_score}, tie {tie})"
    return best, None


def _find_comparison(s):
    """Return (op, value_token, span) for numeric/boolean/string comparisons in s."""
    pats = [
        (r"(?:the number\s+)?(-?\d+)\s*(?:[a-z\-']+\s+){0,4}?ORMORE", "gte"),
        (r"(?:the number\s+)?(-?\d+)\s*(?:[a-z\-']+\s+){0,4}?ORLESS", "lte"),
        (r"\b(?:at least|no less than|not less than|no fewer than|a minimum of)\s+(?:the number\s+)?(-?\d+)", "gte"),
        (r"\b(?:no more than|not more than|at most|a maximum of)\s+(?:the number\s+)?(-?\d+)", "lte"),
        (r"\b(?:more than|greater than|higher than|larger than|bigger than|exceeds|exceeding|in excess of)\s+(?:the number\s+)?(-?\d+)", "gt"),
        (r"\b(?:less than|fewer than|lower than|smaller than)\s+(?:the number\s+)?(-?\d+)", "lt"),
    ]
    found = []
    for p, op in pats:
        for m in re.finditer(p, s):
            found.append((m.start(), op, m.group(1), m.span()))
    found.sort()
    return found


def parse_leaf(s, ctx):
    s = s.strip(" ,.;:")
    s = re.sub(r"^(?:and|or|also|then|if|when)\s+", "", s)
    exp = _expand(s, ctx)
    kinds = _leaf_kinds(s, ctx)
    window, wspan = _window(exp)

    # ---------- operator / value ----------
    op, value, typed = None, None, False
    lm = re.search(r"L(\d+)§", s)
    if re.search(r"\bis missing\b|\bmissing or null|ORNULL|\bis absent\b|\bnot present\b|\bnot set\b|\bhas no value\b", s):
        op, value = "is_missing", None
    elif lm and re.search(r"contains? any of|includes? any of", s):
        op, value = "contains_any", [_value_token(x, ctx) for x in ctx.l[int(lm.group(1))]]
    elif lm and re.search(r"\bnone of|\bnot one of|\bnot any of", s):
        op, value = "not_in", [_value_token(x, ctx) for x in ctx.l[int(lm.group(1))]]
    elif lm and re.search(r"\bone of|\bany of", s):
        op, value = "in", [_value_token(x, ctx) for x in ctx.l[int(lm.group(1))]]

    rest_for_value = s
    if wspan is not None:
        pass
    if op is None:
        m = re.search(r"\b(?:is not equal to|is something other than|is other than|is different from|does not equal|doesn't equal|isn't equal to|is not the same as|not equal to)\s+(.+)$", s)
        if m:
            op, value = "neq", _parse_value_phrase(m.group(1), ctx)
    comps = []
    if op is None:
        comps = _find_comparison(_strip_window(s))

    # ---------- fact ----------
    fact, why = identify_fact(s, exp, kinds, window, ctx)
    if fact is None:
        if os.environ.get("GEMINI_API_KEY"):
            raise CompileError(f"cannot identify fact in: {s!r} ({why})")
        # something the keyword table does not define: reads as missing
        log.warning("undefined fact in leaf %r (%s)", s, why)
        fact = "undefined." + re.sub(r"\W+", "_", s)[:60]
    if fact.startswith("undefined."):
        if op is None:
            comps = _find_comparison(s)
            if comps:
                op, value = comps[0][1], int(comps[0][2])
            else:
                return {"fact": fact, "op": "eq", "value": True, "_frag": True}
        return {"fact": fact, "op": op, "value": value if not isinstance(value, tuple) else value[1]}

    # age band special-case
    if fact == "event.customer.age_band" and op is None:
        m = re.search(r"(18-25|26-35|36-45|46-59|60\+)", exp)
        if m:
            op, value = "eq", m.group(1)
        else:
            m = re.search(r"\b60\s*ORMORE|\b60 or older|\bover 60|60 and (?:above|over|older)", s)
            if m:
                op, value = "eq", "60+"
            else:
                m = re.search(r"(18|26|36|46)\s*(?:to|-|and)\s*(25|35|45|59)", exp)
                if m:
                    op, value = "eq", f"{m.group(1)}-{m.group(2)}"
    if op is None and comps:
        # drop filter thresholds that are part of the feature's own definition
        if fact in ("f.dev_big_60m",):
            comps = [c for c in comps if not (c[2] == "10000" and c[1] == "gte")] or comps[-1:]
        if fact in ("f.small_card_10m",):
            comps = [c for c in comps if not (c[2] == "100" and c[1] == "lte")] or comps[-1:]
        c = comps[-1] if fact.startswith("f.") and len(comps) > 1 else comps[0]
        op, value = c[1], int(c[2])
    if op is None:
        op, value = _eq_value(s, fact, ctx)

    # enum normalisation
    def norm(v):
        if isinstance(v, tuple) and v and v[0] == "WORD":
            e = _enum_norm(fact, v[1])
            if e is None:
                raise CompileError(f"unknown word value {v[1]!r} for {fact}")
            return e
        return v
    if isinstance(value, list):
        value = [norm(v) for v in value]
    else:
        value = norm(value)
    return {"fact": fact, "op": op, "value": value}


def _strip_window(s):
    s = re.sub(r"\b(?:in|during|within|over)?\s*(?:the\s+)?(?:last|past|previous|preceding)?\s*\d+\s+minutes?\s+(?:before|prior to|leading up to|up to)\s+(?:this|the current)\s+[a-z\-]+", " ", s)
    s = re.sub(r"\b(?:in|during|within|over)\s+(?:the\s+)?(?:last|past|previous|preceding)\s+\d+\s+minutes?", " ", s)
    s = re.sub(r"\b\d+[- ]minute\s+(?:window|period)", " ", s)
    return s


def _parse_value_phrase(p, ctx):
    p = p.strip(" ,.;")
    m = re.match(r"(the number -?\d+|the string Q\d+§|Q\d+§|-?\d+|true|false|null)", p)
    if m:
        return _value_token(m.group(1), ctx)
    w = re.match(r"([a-z][a-z0-9+\-]*(?: [a-z][a-z0-9+\-]*)?)", p)
    if w:
        return ("WORD", w.group(1))
    raise CompileError(f"no value in {p!r}")


def _eq_value(s, fact, ctx):
    neg = bool(re.search(r"\bnot\b|\bisn't\b|\bwasn't\b|\bnever\b|\baren't\b", s))
    m = re.search(r"\b(?:equals|is equal to|equal to|is exactly|is set to|is|was|are|=)\s+(the number -?\d+|the string Q\d+§|Q\d+§|-?\d+|true|false|null)\b", s)
    if not m:
        m = re.search(r"(the number -?\d+|the string Q\d+§|Q\d+§|\btrue\b|\bfalse\b|\bnull\b)", s)
    if m:
        v = _value_token(m.group(1), ctx)
        return "eq", v
    # boolean facts said in words
    if fact in BOOL_FACTS:
        positive = BOOL_FACTS[fact](s)
        return "eq", positive
    # enum said in plain words
    for tok in re.findall(r"[a-z][a-z0-9+\-]*(?: famil(?:y|ies))?", s):
        e = _enum_norm(fact, tok)
        if e is not None:
            return "eq", e
    m = re.search(r"\b(?:is|was|equals|are)\s+(-?\d+)\b", s)
    if m:
        return "eq", int(m.group(1))
    raise CompileError(f"no operator/value in {s!r}")


def _neg(s):
    return bool(re.search(r"\bnot\b|\bisn't\b|\bwasn't\b|\baren't\b|\bno longer\b|\bnon-", s))


BOOL_FACTS = {
    "counterparty.is_new": lambda s: not bool(re.search(r"\b(?:already|has|have|had) (?:been )?paid (?:before|previously)|known payee|not (?:a )?new|paid .* before\b(?<!never paid before)", s)) or bool(re.search(r"never", s)),
    "counterparty.confirmed_fraud": lambda s: not _neg(s),
    "txn.geo_is_home": lambda s: not bool(re.search(r"\bnot\b|\baway from\b|\boutside\b|\bother than\b|\bdifferent from\b|\belsewhere\b", s)),
    "event.success": lambda s: not bool(re.search(r"fail|unsuccessful|not", s)),
}


def identify_fact(s, exp, kinds, window, ctx):
    e = exp
    # 1. counterparty built-ins and since-features
    if re.search(r"\bbeneficiar|\badded (?:this|the|that) payee|\bsaved (?:this|the) payee|\badded .* as a (?:payee|beneficiary)", e) and re.search(r"minutes?", e):
        return "counterparty.mins_since_beneficiary_add", None
    if re.search(r"\bfirst paid\b|\bfirst (?:payment|paid|sent)\b.*\bdays\b|\bdays\b.*\bfirst paid", e) and re.search(r"\bdays?\b", e):
        return "counterparty.first_seen_days", None
    if re.search(r"\bconfirmed\b|\bfraudster\b|\bknown fraud", e) and re.search(r"payee|counterparty|recipient", e):
        return "counterparty.confirmed_fraud", None

    hist = window is not None or _measure(e) in ("since", "distinct", "max", "sum", "latest") or \
        re.search(r"\bnumber of\b|\btimes\b|\bhow many\b|\bearlier\b|\balready\b", e)
    # memo: current vs earlier
    if re.search(r"\bmemo|\bnote\b", e):
        if re.search(r"\b(?:latest|most recent|last|previous|prior|preceding|earlier)\b", e) and not re.search(r"\b(?:this|current) (?:transfer|payment|cash-?out|one)'?s? memo|memo (?:on|of) this\b", e):
            if "MFS_CASHOUT" in kinds:
                return "f.last_out_memo", None
            return "f.last_memo", None
        return "event.memo", None
    if hist and kinds and (window is not None or _measure(e) is not None):
        f, why = match_feature(e, kinds, window, s)
        if f:
            return f, None
        if window is not None or _measure(e) in ("since", "distinct", "max", "sum", "count"):
            # defined-looking history fact that the table does not have: missing
            return "undefined." + re.sub(r"\W+", "_", s)[:60], why
    if re.search(r"\breset method|\bmethod\b", e) and re.search(r"\b(?:latest|most recent|last|previous|prior)\b", e):
        return "f.last_reset_method", None
    if re.search(r"\bnew device\b", e) and re.search(r"device change|changed|moved|latest|last|most recent", e) and not re.search(r"minutes", e):
        return "f.new_device", None

    # 2. built-ins
    if re.search(r"\bbalance\b|could still spend|can still spend|available (?:funds|money)", e):
        return "account.balance", None
    if re.search(r"\bper ?cent\b|%|\bpercentage\b|\bpct\b", e) and re.search(r"average|monthly", e):
        return "txn.amount_pct_of_monthly_avg", None
    if re.search(r"\bhour\b|o'clock|\bclock\b", e):
        return "txn.hour", None
    if re.search(r"\bhome\b|\busual (?:city|district|place|location)", e) and not re.search(r"Q\d+§", s):
        return "txn.geo_is_home", None
    if re.search(r"first[- _]seen|date (?:on which )?(?:this |the )?customer first paid|date .* first paid", e) and not re.search(r"\bdays\b", e):
        return "event.counterparty.first_seen", None
    if re.search(r"never (?:been )?paid|paid (?:them |this payee |that payee )?before|new payee|payee is new|payee (?:was|is) new|is new to|first[- ]time payee|known payee|unknown payee|payee .* never", e):
        return "counterparty.is_new", None

    # 3. event fields
    if re.search(r"\baverage monthly|monthly average|\bavg monthly", e):
        return "event.customer.avg_monthly_out", None
    if re.search(r"\baccount (?:was )?opened|\b(?:been )?open for|\baccount has been open|\baccount age|\baccount is \S+ days old|\bdays since (?:the )?(?:account|it) was opened|\bopened\b", e):
        return "event.customer.account_age_days", None
    if re.search(r"\blast active|\binactive|\bdormant|\blast activity|\bsince .* last (?:active|activity|used)|\blast used", e):
        return "event.customer.last_active_days", None
    if re.search(r"\bage band|\baged\b|\byears old|\bage\b", e):
        return "event.customer.age_band", None
    if re.search(r"\bsegment\b", e) or (re.search(r"\b(?:students?|salaried|business|elderly|expat|general)\b", e)
                                        and re.search(r"customer|client|person|people|account holder|segment|they", e)):
        return "event.customer.segment", None
    if re.search(r"\brail\b|\bsent (?:by|over|via|through|on)\b|\b(?:by|over|via|through|on|using)\s+(?:npsb|beftn|rtgs|internal)\b", e):
        return "event.rail", None
    if re.search(r"\bmerchant", e):
        if re.search(r"categor|sells|kind of|type of", e):
            return "event.merchant.category", None
        if re.search(r"countr", e):
            return "event.merchant.country", None
        return "event.merchant.id", None
    if re.search(r"\bentry mode|\bonline\b|\bpoint of sale\b|\bpos\b|\bin person|\bin store", e):
        return "event.entry_mode", None
    if re.search(r"\bbiller|\bbill categor|\bkind of bill|\btype of bill|\bbill (?:is|was) (?:for|an?)", e):
        return "event.biller_category", None
    if re.search(r"\bagent\b", e):
        return "event.agent_id", None
    if re.search(r"\bpayee'?s? name|\bname of the payee|\bpayee is named|\bpayee called|\bcounterparty name|\bname\b", e):
        return "event.counterparty.name", None
    if re.search(r"\bpayee'?s? bank|\bbank of the payee|\bbank\b", e):
        return "event.counterparty.bank", None
    if re.search(r"\bpayee'?s? account|\bpayee account|\baccount of the payee|\bsent to account", e):
        return "event.counterparty.account_id", None
    if re.search(r"\bcountry\b", e) and re.search(r"remittance|from abroad|came from", e):
        return "event.source_country", None
    if re.search(r"\bcard\b", e) and re.search(r"Q\d+§", s):
        return "event.card_id", None
    if re.search(r"\bdevice\b", e):
        return "event.device_id", None
    if re.search(r"\bcustomer(?:'s)? (?:id|identifier)\b|\bcustomer is Q", e):
        return "event.customer.id", None
    if re.search(r"\bhome\b|\busual (?:city|district|place|location)", e):
        return "event.customer.home_geo", None
    if re.search(r"\bgeo\b|\bcity\b|\bdistrict\b|\blocation\b|\bplace\b|\bmade (?:in|from)\b|\bfrom Q|\bin Q", e):
        return "event.geo", None
    if re.search(r"\baccount(?: id)?\b.*Q\d+§", e):
        return "event.account_id", None
    if re.search(r"\bamount\b|\btaka\b|\bsize of (?:the|this)", e):
        return "event.amount", None
    if re.search(r"\bevent type\b|\btype of (?:the )?event\b|\bkind of event\b", e):
        return "event.type", None
    if re.search(r"\b(?:event )?type\b|\bkind of event\b|\bit(?:'s| is) (?:an? )?K?", e) and kinds:
        return "event.type", None
    return None, "no cue"


# --------------------------------------------------------------------------
# entry points
# --------------------------------------------------------------------------
def preprocess(text):
    ctx = Ctx()
    t = protect_quotes(text, ctx)
    t = t.replace("’", "'").replace("‘", "'")
    t = t.lower()
    # placeholders were lower-cased: restore their tags
    t = re.sub(r"\b([qplk])(\d+)§", lambda m: m.group(1).upper() + m.group(2) + "§", t)
    t = protect_parens(t, ctx)
    t = re.sub(r"\bor more\b", " ORMORE ", t)
    t = re.sub(r"\bor fewer\b|\bor less\b", " ORLESS ", t)
    t = re.sub(r"\bmissing or null\b", " is missing ORNULL ", t)
    t = re.sub(r"\bis is missing\b", "is missing", t)
    t = re.sub(r"(?:,\s*)?(?:with\s+)?both ends (?:of the window )?(?:included|counted|inclusive)", " ", t)
    t = re.sub(r"\bon top of (?:both of )?(?:those|that|these|this|them)(?: two)?\b", " also ", t)
    cur = r"(?:this one|the current one|this event|the current event|this payment|the current payment|this transfer|this cash-?out|this card payment|this bill payment|this transaction)"
    t = re.sub(rf",?\s*\b(?:not counting|not including|excluding|without counting|leaving out)\s+{cur}\s*,?", " EXCCUR ", t)
    t = re.sub(rf",?\s*\b{cur}\s+(?:not counted|not included|excluded)\s*,?", " EXCCUR ", t)
    t = re.sub(rf",?\s*\b(?:including|counting|plus|as well as|together with|along with)\s+{cur}(?:\s+(?:itself|too|as well))?\s*,?", " INCCUR ", t)
    t = re.sub(rf",?\s*\b{cur}\s+(?:included|counted|too|as well|also counts|counts too)\s*,?", " INCCUR ", t)
    t = re.sub(r",?\s*\bup to and including\s+" + cur + r"\s*,?", " INCCUR ", t)
    t = protect_value_lists(t, ctx)
    t = protect_kinds(t, ctx)
    t = re.sub(r"\s+", " ", t).strip()
    return t, ctx


def compile_text(text):
    t, ctx = preprocess(text)
    dec, reason, freeze, stop, rest = extract_outcome(t)
    cond_s = condition_text(rest)
    if not cond_s:
        when = {"all": []}
    else:
        try:
            when = parse_cond(cond_s, ctx)
        except CompileError as e:
            from . import llm
            got = llm.compile_with_llm(text)
            if got is not None:
                return got
            # outcome is known; an unreadable condition reads a missing fact
            log.warning("condition unreadable (%s): %r", e, text)
            when = {"fact": "undefined.unparsed_condition", "op": "eq", "value": True}
    when = _simplify(when)
    return {"when": when, "then": {"decision": dec, "reason": reason, "freeze": freeze}, "stop": stop}


def _drop_noise(kids):
    """A leaf with no value and no comparison that names nothing is filler, not a condition."""
    real = [k for k in kids if not k.get("_frag")]
    if real and len(real) < len(kids):
        log.info("dropping filler fragments: %s", [k["fact"] for k in kids if k.get("_frag")])
        return real
    return kids


def _simplify(c):
    if "all" in c:
        kids = _drop_noise([_simplify(k) if "fact" not in k else k for k in c["all"]])
        kids = [_simplify(k) for k in kids]
        if len(kids) == 1:
            return kids[0]
        return {"all": kids}
    if "any" in c:
        kids = _drop_noise([_simplify(k) if "fact" not in k else k for k in c["any"]])
        kids = [_simplify(k) for k in kids]
        if len(kids) == 1:
            return kids[0]
        return {"any": kids}
    if "not" in c:
        return {"not": _simplify(c["not"])}
    return {"fact": c["fact"], "op": c["op"], "value": c.get("value")}


def compile_rule(rule):
    text = rule["text"]
    if text in _CACHE:
        body = _CACHE[text]
    else:
        body = None
        try:
            body = compile_text(text)
        except Exception as e:
            log.warning("parser failed on rule %s: %s", rule.get("id"), e)
            from . import llm
            body = llm.compile_with_llm(text)
            if body is None:
                raise CompileError(str(e))
        _CACHE[text] = body
        try:
            from . import llm
            llm.crosscheck(rule.get("id"), text, body)
        except Exception:
            pass
    return {"id": rule["id"], "priority": rule["priority"], "enabled": rule["enabled"], **body}


def compile_ruleset(raw):
    import time
    from . import llm
    llm.DEADLINE[0] = time.time() + 5.0  # total synchronous LLM budget for this ruleset
    out = []
    for r in raw.get("rules", []):
        if not r.get("enabled", True):
            out.append({"id": r["id"], "priority": r["priority"], "enabled": False,
                        "when": {"all": []}, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
                        "stop": False})
            continue
        try:
            out.append(compile_rule(r))
        except CompileError:
            return None
    return out
