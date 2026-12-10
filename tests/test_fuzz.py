"""Fuzz: mutate valid events; the service must never return 500 or non-JSON."""
import json, random, sys, urllib.request, urllib.error, uuid, copy
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
def post(raw):
    req = urllib.request.Request(BASE + "/decide", data=raw, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())
night = json.load(open(sys.argv[2] if len(sys.argv) > 2 else "/mnt/project-files/Night_Watch_Night_0.json"))
evs = [d["event"] for d in night["deliveries"]]
sid = "FZ-" + uuid.uuid4().hex[:6]
start = dict(evs[0], session_id=sid)
print(post(json.dumps(start).encode()))
JUNK = [None, True, False, 0, -1, 1.5, "", "x", [], {}, 2**70, "2026-12-10T22:30:00+06:00"]
bad = 0
random.seed(1)
counts = {}
for i in range(250):
    e = copy.deepcopy(random.choice(evs[1:]))
    e["session_id"] = sid
    e["seq"] = random.randint(100, 10**6)
    # pick a random path
    paths = []
    def walk(o, pre):
        for k, v in o.items():
            paths.append(pre + [k])
            if isinstance(v, dict):
                walk(v, pre + [k])
    walk(e, [])
    p = random.choice(paths)
    tgt = e
    for k in p[:-1]:
        tgt = tgt[k]
    if random.random() < 0.3:
        del tgt[p[-1]]
    else:
        tgt[p[-1]] = random.choice(JUNK)
    st, body = post(json.dumps(e).encode())
    counts[(st, body.get("error", body.get("decision")))] = counts.get((st, body.get("error", body.get("decision"))), 0) + 1
    if st not in (200, 400, 409, 422):
        bad += 1
        print("BAD", st, p, body)
for raw in [b"", b"null", b"123", b'"s"', b"\xff\xfe", b'{"a":', b"[]", b"{}"]:
    st, body = post(raw)
    print(raw[:10], st, body)
print(counts)
print("bad statuses:", bad)
