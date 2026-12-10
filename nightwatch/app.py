"""HTTP layer: GET /health, POST /decide."""
import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .validate import validate, Invalid
from .session import Session
from .util import MONEY

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
app = FastAPI(title="Night Watch")
SESSIONS = {}


def err(status, code):
    return JSONResponse(status_code=status, content={"error": code})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/")
async def root():
    return {"service": "Night Watch", "status": "ok", "endpoints": ["GET /health", "POST /decide"]}


@app.get("/debug/crosscheck")
async def debug_crosscheck():
    from .llm import CROSSCHECK
    from .llm import _keys
    return {"enabled": bool(_keys()), "keys": len(_keys()), **CROSSCHECK}


@app.post("/decide")
async def decide(request: Request):
    try:
        return await _decide(request)
    except Exception:
        logging.exception("unexpected error in /decide")
        return JSONResponse(status_code=200, content={"decision": "ACK", "reason_codes": ["NONE"],
                                                      "matched_rules": [], "actions": []})


async def _decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return err(400, "MALFORMED_JSON")
    if not isinstance(ev, dict):
        return err(400, "MALFORMED_JSON")
    try:
        validate(ev)
    except Invalid as e:
        return err(400, e.code)

    sid = ev["session_id"]
    sess = SESSIONS.get(sid)
    if sess is None:
        if ev["type"] != "SESSION_START":
            return err(400, "UNKNOWN_SESSION")
        sess = Session(sid, ev["config"])
        SESSIONS[sid] = sess

    if ev["type"] in MONEY:
        if ev["account_id"] not in sess.accounts:
            return err(400, "UNKNOWN_ACCOUNT")
        if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
            if ev["counterparty"]["account_id"] not in sess.accounts:
                return err(400, "UNKNOWN_ACCOUNT")

    status, body = await sess.submit(ev)
    return JSONResponse(status_code=status, content=body)
