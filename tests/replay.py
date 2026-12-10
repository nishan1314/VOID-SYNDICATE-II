"""Replay a Night file against a running service and diff every graded field.

usage: python tests/replay.py NIGHT.json [BASE_URL]
Deliveries in an "ooo" wave block are sent concurrently in the listed order.
"""
import json
import sys
import threading
import time
import urllib.request
import urllib.error
import uuid

base = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
night = json.load(open(sys.argv[1]))
suffix = "-" + uuid.uuid4().hex[:6]


def post(ev):
    ev = dict(ev)
    ev["session_id"] = ev["session_id"] + suffix
    req = urllib.request.Request(base + "/decide", data=json.dumps(ev).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


GRADED = ["decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts", "error"]
fails = 0


def check(d, status, body):
    global fails
    exp = d["body"]
    bad = []
    if status != d["status"]:
        bad.append(f"status {status} != {d['status']}")
    for k in GRADED:
        if k == "facts":
            for fk, fv in (exp.get("facts") or {}).items():
                if (body.get("facts") or {}).get(fk, "<absent>") != fv:
                    bad.append(f"facts.{fk}: {(body.get('facts') or {}).get(fk, '<absent>')} != {fv}")
        elif k in exp and body.get(k) != exp.get(k):
            bad.append(f"{k}: {body.get(k)} != {exp.get(k)}")
    seq = d["event"].get("seq")
    if bad:
        fails += 1
        print(f"FAIL seq {seq}: " + "; ".join(bad))
    else:
        print(f"ok   seq {seq} {d['event'].get('type')} -> {status} {body.get('decision', body.get('error'))}")


dl = night["deliveries"]
i = 0
while i < len(dl):
    d = dl[i]
    if d.get("wave") == "seq":
        check(d, *post(d["event"]))
        i += 1
        continue
    blk = [d]
    j = i + 1
    while j < len(dl) and dl[j].get("wave") == d.get("wave") and dl[j].get("block") == d.get("block"):
        blk.append(dl[j])
        j += 1
    results = [None] * len(blk)

    def run(k):
        results[k] = post(blk[k]["event"])
    ths = []
    for k in range(len(blk)):
        t = threading.Thread(target=run, args=(k,))
        t.start()
        ths.append(t)
        time.sleep(0.05)
    for t in ths:
        t.join()
    for k in range(len(blk)):
        check(blk[k], *results[k])
    i = j
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
